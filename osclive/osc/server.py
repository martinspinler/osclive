import sys
import time
import socket
import struct
import socketserver
import threading

from contextlib import contextmanager

import netifaces

from zeroconf import ServiceInfo, Zeroconf

from typing import Any, Tuple, Optional, Generator, Union

from pythonosc.osc_message_builder import OscMessageBuilder
from pythonosc.osc_message import OscMessage
from pythonosc.osc_bundle import OscBundle
from pythonosc.osc_bundle_builder import OscBundleBuilder, IMMEDIATELY
from pythonosc.osc_packet import OscPacket

type OscValue = Union[int, float, str, bytes, bool]

DispatchedOscCb = Any


SEND_TIMEOUT = 1  # seconds
MAX_BUNDLE = 32   # messages


class TCPOSCRequestHandler(socketserver.BaseRequestHandler):
    server: "TCPOSCServer"  # type: ignore[assignment]

    def setup(self) -> None:
        super().setup()
        print("TCP OSC client connected", self.client_address)
        self.server.clients.append(self)
        self._bundle: Optional[list[OscMessage]] = None
        self._bundle_inner = 0
        # Serializes all sends on this connection. init() runs in the handler
        # thread while level/callback updates run in backend threads; without
        # this lock concurrent sendall() calls corrupt the TCP stream and
        # concurrent bundle() state access loses messages.
        # RLock (reentrant): bundle() may call send_bundle() -> send_msg()
        # while already holding the lock in the same thread.
        self._send_lock = threading.RLock()

        # Don't use settimeout(): it would apply to recv() of an idle client too
        if sys.platform == "win32":
            timeout = struct.pack("I", SEND_TIMEOUT * 1000)
        else:
            # 67 = SO_SNDTIMEO_NEW, 32-bit systems with 64-bit time_t
            timeout = struct.pack("qq" if socket.SO_SNDTIMEO == 67 else "ll", SEND_TIMEOUT, 0)
        self.request.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, timeout)

    def _recv(self, size: int) -> bytes:
        recv = bytes()
        while len(recv) != size:
            if self.request is None:
                raise ConnectionError
            b = self.request.recv(size - len(recv))
            if not b:
                raise ConnectionError

            recv += b
        return recv

    def handle(self) -> None:
        try:
            while True:
                data = self._recv(4)
                size = int.from_bytes(data, byteorder='big')
                data = self._recv(size)
                for m in OscPacket(data).messages:
                    self.handle_message(m.message.address, *m.message.params)
        except ConnectionError:
            pass

    def finish(self) -> None:
        print("TCP OSC client disconnected", self.client_address)
        self.server.clients.remove(self)
        super().finish()

    def handle_message(self, address: str, *params: *Tuple[OscValue, ...]) -> None:
        pass

    @contextmanager
    def bundle(self) -> Generator["TCPOSCRequestHandler", None, None]:
        with self._send_lock:
            if self._bundle_inner == 0:
                self._bundle = []
            self._bundle_inner += 1
        try:
            yield self
        finally:
            with self._send_lock:
                self._bundle_inner -= 1
                if self._bundle_inner == 0:
                    if self._bundle:
                        bundle_msgs = self._bundle
                        self._bundle = None
                        self.send_bundle(bundle_msgs)
                    else:
                        self._bundle = None

    def send_bundle(self, msg_list: list[OscMessage]) -> None:
        # Split long lists, the bridge forwards each bundle as one UDP packet
        for i in range(0, len(msg_list), MAX_BUNDLE):
            bb = OscBundleBuilder(IMMEDIATELY)
            for msg in msg_list[i:i + MAX_BUNDLE]:
                bb.add_content(msg)
            self.send_msg(bb.build())

    def send_message(self, address: str, *values: *Tuple[OscValue, ...]) -> None:
        builder = OscMessageBuilder(address=address)
        for val in values:
            builder.add_arg(val)
        msg = builder.build()
        with self._send_lock:
            if self._bundle is not None:
                self._bundle.append(msg)
            else:
                self._send_msg_locked(msg)

    def send_msg(self, msg: OscMessage | OscBundle) -> None:
        with self._send_lock:
            self._send_msg_locked(msg)

    def _send_msg_locked(self, msg: OscMessage | OscBundle) -> None:
        # Caller must hold self._send_lock.
        try:
            self.request.sendall(msg.size.to_bytes(length=4, byteorder='big') + msg.dgram)
        except OSError:
            # Client is gone or doesn't read its data. The message may be sent
            # partially, so the stream isn't usable anymore. The shutdown wakes
            # up the handler thread, which does the cleanup.
            try:
                self.request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class DispatchedOSCRequestHandler(TCPOSCRequestHandler):
    # TODO: Fix Any, see callback below
    def map(self, path: str, callback: DispatchedOscCb, *args: *Tuple[Any, ...]) -> None:
        self._dispatcher_maps[path] = (callback, args)

    def setup(self) -> None:
        super().setup()
        self._dispatcher_maps: dict[str, Tuple[DispatchedOscCb, Tuple[Any]]] = {}

    def handle_message(self, address: str, *values: *Tuple[OscValue, ...]) -> None:
        mapping = self._dispatcher_maps.get(address)
        if mapping:
            callback, args = mapping
            callback(address, *args, *values)


class TCPOSCServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    clients: list[TCPOSCRequestHandler]
    _server_thread: Optional[threading.Thread]

    def __init__(self, server_address: Tuple[str, int], RequestHandlerClass: type[DispatchedOSCRequestHandler]) -> None:
        self._server_thread = None
        super().__init__(server_address, RequestHandlerClass)

    def server_activate(self) -> None:
        self.clients = []
        super().server_activate()

    def shutdown(self) -> None:
        for c in self.clients:
            try:
                c.request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:
                c.request.close()
        super().shutdown()

    def start(self) -> None:
        if self._server_thread is not None:
            raise RuntimeError
        self._server_thread = threading.Thread(target=self.serve_forever)
        self._server_thread.start()

    def stop(self) -> None:
        if self._server_thread is None:
            raise RuntimeError
        self.shutdown()
        self._server_thread.join()


def getIPv4Addresses() -> dict[str, str]:
    ret = {}
    for i in netifaces.interfaces():
        if i == 'lo':
            continue
        try:
            ret[i] = netifaces.ifaddresses(i)[netifaces.AF_INET][0]['addr']
        except KeyError:
            pass
    return ret


class ZCPublisher(threading.Thread):
    def __init__(self, name: str, port: int, allowed_ips: list[str] | None = None) -> None:
        self._stop_event = threading.Event()
        self._zc_svcs: dict[str, tuple[Zeroconf, ServiceInfo]] = {}
        super().__init__(target=self._run, args=(port, name, allowed_ips))
        self.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.join()

    def _run(self, port: int, name: str, allowed_ips: list[str] | None) -> None:
        zc_service = "_osc._tcp.local."

        while not self._stop_event.is_set():
            # Workaround to publish all IP addresses
            for ifname, ip in getIPv4Addresses().items():
                zc_name = f"{name}_{ifname}_{port}.{zc_service}"
                if ip in self._zc_svcs or (allowed_ips is not None and ip not in allowed_ips):
                    continue
                si = ServiceInfo(zc_service, zc_name, port, addresses=[ip])  # type: ignore[list-item]
                zc = Zeroconf([ip])
                zc.register_service(si)
                print("Zeroconf register %s on IP %s" % (zc_name, ip))
                self._zc_svcs.update({ip: (zc, si)})
            time.sleep(1)

        for ip, (zc, si) in self._zc_svcs.items():
            zc.close()
