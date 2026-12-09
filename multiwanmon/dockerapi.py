"""A minimal Docker Engine API client over the Unix socket. Standard library only."""

import http.client
import json
import socket
from urllib.parse import quote

SOCKET = "/var/run/docker.sock"
GW_PRIORITY = -100


class DockerError(Exception):
    pass


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class Docker:
    def __init__(self, path: str = SOCKET) -> None:
        self.path = path

    def _request(self, method: str, url: str, body=None, timeout: float = 30,
                 accept=(200, 201, 204), raw: bool = False):
        connection = _UnixConnection(self.path, timeout)
        try:
            payload = None if body is None else json.dumps(body)
            connection.request(method, url, payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read()
        except OSError as error:
            raise DockerError("Docker socket: %s" % error) from error
        finally:
            connection.close()
        if response.status not in accept:
            try:
                message = json.loads(data)["message"]
            except (ValueError, KeyError, TypeError):
                message = data.decode("utf-8", "replace")
            raise DockerError("{} {}: {} {}".format(method, url, response.status, message))
        if raw:
            return data
        return json.loads(data) if data else None

    def available(self) -> bool:
        try:
            self._request("GET", "/_ping", raw=True, timeout=5)
            return True
        except DockerError:
            return False

    def container(self, name: str) -> dict:
        return self._request("GET", "/containers/%s/json" % quote(name))

    def network(self, name: str) -> dict | None:
        try:
            return self._request("GET", "/networks/%s" % quote(name))
        except DockerError as error:
            if ": 404 " in str(error):
                return None
            raise

    def create_ipvlan(self, name: str, parent: str, subnet: str, gateway: str) -> None:
        self._request("POST", "/networks/create", {
            "Name": name, "Driver": "ipvlan",
            "Options": {"parent": parent, "ipvlan_mode": "l2"},
            "IPAM": {"Config": [{"Subnet": subnet, "Gateway": gateway}]}})

    def remove_network(self, name: str) -> None:
        self._request("DELETE", "/networks/%s" % quote(name), accept=(204, 404))

    def connect(self, network: str, container: str, ip: str) -> None:
        # The low gateway priority (Docker 28+) keeps the bridge as the container's gateway
        # network. Without it Docker may pick this network and drop the published port.
        self._request("POST", "/networks/%s/connect" % quote(network), {
            "Container": container,
            "EndpointConfig": {"IPAMConfig": {"IPv4Address": ip},
                               "GwPriority": GW_PRIORITY}}, accept=(200,))

    def disconnect(self, network: str, container: str) -> None:
        """Best effort: not being connected, or the network not existing, is fine."""
        try:
            self._request("POST", "/networks/%s/disconnect" % quote(network),
                          {"Container": container, "Force": True}, accept=(200,))
        except DockerError:
            pass

    def run(self, image: str, command: list[str], binds=(), network: str = "host",
            timeout: int = 30) -> str:
        """Run a short-lived container to its end and return what it printed."""
        created = self._request("POST", "/containers/create", {
            "Image": image, "Entrypoint": command[:1], "Cmd": command[1:], "Tty": True,
            "HostConfig": {"NetworkMode": network, "Binds": list(binds)}})
        ident = created["Id"]
        try:
            self._request("POST", "/containers/%s/start" % ident)
            self._request("POST", "/containers/%s/wait" % ident, timeout=timeout)
            output = self._request("GET", "/containers/%s/logs?stdout=1&stderr=1" % ident,
                                   raw=True)
        finally:
            self._request("DELETE", "/containers/%s?force=1" % ident, accept=(204, 404))
        return output.decode("utf-8", "replace")
