"""Optional stable LAN hostname for a server that moves between networks."""
import asyncio
import inspect
import ipaddress
import re
import socket


class LanDiscovery:
    SERVICE_TYPE = "_xiaozhi._tcp.local."

    def __init__(self, config, ip_provider, logger):
        server = config.get("server", {})
        self.options = server.get("lan_discovery", {})
        self.enabled = isinstance(self.options, dict) and self.options.get("enabled") is True
        self.port = server.get("port", 8000)
        self.ip_provider = ip_provider
        self.logger = logger
        self.hostname = ""
        self.address = None
        self._zc = None
        self._info = None
        self._registered = False

    def _validate(self):
        hostname = self.options.get("hostname", "")
        if not isinstance(hostname, str):
            raise ValueError("hostname must be a single .local name")
        hostname = hostname.lower().rstrip(".")
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local", hostname):
            raise ValueError("hostname must be a single .local name")
        self.hostname = hostname
        self.port = int(self.port)
        if not 1 <= self.port <= 65535:
            raise ValueError("invalid service port")
        interface = self.options.get("interface")
        if interface is not None and (not isinstance(interface, str) or not interface.strip()):
            raise ValueError("interface must be a nonempty adapter name")

    def local_address(self):
        """An explicit LAN adapter must never fall back to a VPN route."""
        if not self.enabled:
            return self.ip_provider()
        interface = self.options.get("interface")
        if interface is None:
            return self.ip_provider()
        if not isinstance(interface, str) or not interface.strip():
            return None
        import psutil
        state = psutil.net_if_stats().get(interface)
        if state is None or not state.isup:
            return None
        for address in psutil.net_if_addrs().get(interface, ()):
            if address.family != socket.AF_INET:
                continue
            try:
                ip = ipaddress.IPv4Address(address.address)
            except (ValueError, TypeError):
                continue
            if not (ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local):
                return str(ip)
        return None

    def _create_registration(self, address):
        # Keep ordinary and cloud deployments usable without this optional service.
        from zeroconf import IPVersion, ServiceInfo
        from zeroconf.asyncio import AsyncZeroconf

        info = ServiceInfo(
            self.SERVICE_TYPE,
            self.hostname[:-6] + "." + self.SERVICE_TYPE,
            addresses=[socket.inet_aton(address)],
            port=self.port,
            properties={"path": "/xiaozhi/v1/"},
            server=self.hostname + ".",
            host_ttl=15,
            other_ttl=60,
        )
        return AsyncZeroconf(interfaces=[address], ip_version=IPVersion.V4Only), info

    @staticmethod
    async def _complete(operation):
        # Zeroconf returns a second awaitable for the actual announcements.
        result = await asyncio.wait_for(operation, timeout=5)
        if inspect.isawaitable(result):
            await asyncio.wait_for(result, timeout=5)

    async def refresh(self, address):
        try:
            ip = ipaddress.IPv4Address(address)
            usable = not (ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local)
        except (ValueError, TypeError):
            usable = False
        if not usable:
            await self.close()
            return
        address = str(ip)
        if address == self.address and self._registered:
            return
        await self.close()
        self._zc, self._info = self._create_registration(address)
        try:
            await self._complete(self._zc.async_register_service(self._info, allow_name_change=False))
            self._registered = True
            self.address = address
        except BaseException:
            await self.close()
            raise
        self.logger.info("局域网服务名 {} -> {}", self.hostname, address)

    async def close(self):
        zc, info, registered = self._zc, self._info, self._registered
        self._zc = self._info = self.address = None
        self._registered = False
        if zc is None:
            return
        try:
            if registered:
                await self._complete(zc.async_unregister_service(info))
        except Exception as error:
            self.logger.warning("局域网旧地址撤销失败: {}", type(error).__name__)
        finally:
            try:
                await asyncio.wait_for(zc.async_close(), timeout=5)
            except Exception as error:
                self.logger.warning("局域网公告关闭失败: {}", type(error).__name__)

    async def run(self):
        if not self.enabled:
            return
        try:
            self._validate()
        except (ValueError, TypeError):
            self.logger.warning("局域网服务名配置无效，应填写单个 xxx.local 主机名")
            return
        try:
            while True:
                try:
                    address = await asyncio.to_thread(self.local_address)
                    await self.refresh(address)
                except Exception as error:
                    self.logger.warning("局域网服务名暂不可用，15秒后重试: {}", type(error).__name__)
                await asyncio.sleep(15)
        finally:
            await self.close()
