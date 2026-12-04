import asyncio
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.utils.lan_discovery import LanDiscovery


@pytest.fixture
def discovery():
    service = LanDiscovery(
        {"server": {"port": 8000, "lan_discovery": {"enabled": True, "hostname": "xz-test.local"}}},
        lambda: "192.168.3.180", SimpleNamespace(info=Mock(), warning=Mock()),
    )
    service._validate()
    return service


def registration():
    return SimpleNamespace(
        async_register_service=AsyncMock(), async_unregister_service=AsyncMock(), async_close=AsyncMock(),
    ), object()


@pytest.mark.asyncio
async def test_disabled_never_opens_multicast_sockets():
    service = LanDiscovery({}, Mock(side_effect=AssertionError), Mock())
    await service.run()


@pytest.mark.parametrize("hostname", ["", "192.168.3.180", "other.example.com", "http://x.local", "-x.local", "x.y.local"])
@pytest.mark.asyncio
async def test_invalid_names_do_not_break_voice_startup(hostname):
    service = LanDiscovery({"server": {"lan_discovery": {"enabled": True, "hostname": hostname}}}, Mock(), Mock())
    await service.run()
    service.ip_provider.assert_not_called()
    service.logger.warning.assert_called_once()


@pytest.mark.asyncio
async def test_ip_change_withdraws_old_address_and_unchanged_ip_keeps_registration(discovery):
    first, second = registration(), registration()
    discovery._create_registration = Mock(side_effect=[first, second])
    await discovery.refresh("192.168.0.200")
    await discovery.refresh("192.168.0.200")
    assert discovery._create_registration.call_count == 1
    await discovery.refresh("192.168.3.180")
    first[0].async_unregister_service.assert_awaited_once_with(first[1])
    first[0].async_close.assert_awaited_once()
    assert discovery.address == "192.168.3.180"
    await discovery.close()
    second[0].async_close.assert_awaited_once()


@pytest.mark.asyncio
async def test_wifi_unavailable_removes_stale_advertisement(discovery):
    zc, info = registration()
    discovery._create_registration = Mock(return_value=(zc, info))
    await discovery.refresh("192.168.3.180")
    await discovery.refresh("127.0.0.1")
    assert discovery.address is None
    zc.async_unregister_service.assert_awaited_once_with(info)
    zc.async_close.assert_awaited_once()


@pytest.mark.asyncio
async def test_dhcp_failure_cannot_advertise_a_link_local_address(discovery):
    zc,info=registration()
    discovery._create_registration=Mock(return_value=(zc,info))
    await discovery.refresh('192.168.0.200')
    await discovery.refresh('169.254.10.20')
    assert discovery.address is None
    assert discovery._create_registration.call_count==1
    zc.async_close.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_registration_closes_socket_and_can_retry(discovery):
    failed, healthy = registration(), registration()
    failed[0].async_register_service.side_effect = OSError("network unavailable")
    discovery._create_registration = Mock(side_effect=[failed, healthy])
    with pytest.raises(OSError):
        await discovery.refresh("192.168.3.180")
    failed[0].async_close.assert_awaited_once()
    assert discovery.address is None
    await discovery.refresh("192.168.3.180")
    assert discovery.address == "192.168.3.180"
    await discovery.close()


@pytest.mark.asyncio
async def test_cancel_closes_announcement_without_affecting_voice(discovery):
    zc, info = registration()
    started = asyncio.Event()
    async def announce(*args, **kwargs):
        started.set()
    zc.async_register_service.side_effect = announce
    discovery._create_registration = Mock(return_value=(zc, info))
    task = asyncio.create_task(discovery.run())
    await asyncio.wait_for(started.wait(), 2)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    zc.async_close.assert_awaited_once()
    assert discovery.address is None


@pytest.mark.asyncio
async def test_managed_mode_keeps_local_hostname_and_remote_auth(monkeypatch):
    from config import config_loader
    monkeypatch.setattr(config_loader, "init_service", Mock())
    monkeypatch.setattr(config_loader, "get_server_config", AsyncMock(return_value={"server": {"auth": {"enabled": True}}}))
    local = {"manager-api": {"url": "http://localhost/"}, "server": {"lan_discovery": {"enabled": True, "hostname": "xz-test.local"}}}
    result = await config_loader.get_config_from_api_async(local)
    assert result["server"]["lan_discovery"] == local["server"]["lan_discovery"]
    assert result["server"]["auth"]["enabled"] is True


def test_explicit_wifi_adapter_tracks_its_address_and_ignores_vpn_default(discovery,monkeypatch):
    import psutil
    discovery.options['interface']='WLAN'
    discovery.ip_provider=Mock(return_value='10.255.0.2')
    addrs={'WLAN':[SimpleNamespace(family=socket.AF_INET,address='192.168.0.200')],
           'VPN':[SimpleNamespace(family=socket.AF_INET,address='10.255.0.2')]}
    monkeypatch.setattr(psutil,'net_if_stats',lambda:{'WLAN':SimpleNamespace(isup=True)})
    monkeypatch.setattr(psutil,'net_if_addrs',lambda:addrs)
    assert discovery.local_address()=='192.168.0.200'
    addrs['WLAN'][0].address='192.168.3.180'
    assert discovery.local_address()=='192.168.3.180'
    discovery.ip_provider.assert_not_called()


@pytest.mark.parametrize('kind',['missing','down','link_local','loopback','ipv6_only'])
def test_unavailable_explicit_adapter_cannot_publish_a_virtual_or_stale_ip(discovery,monkeypatch,kind):
    import psutil
    discovery.options['interface']='WLAN'
    discovery.ip_provider=Mock(side_effect=AssertionError('must not use VPN fallback'))
    monkeypatch.setattr(psutil,'net_if_stats',lambda:{} if kind=='missing' else {'WLAN':SimpleNamespace(isup=kind!='down')})
    address='169.254.1.2' if kind=='link_local' else '127.0.0.1' if kind=='loopback' else 'fe80::1'
    monkeypatch.setattr(psutil,'net_if_addrs',lambda:{'WLAN':[SimpleNamespace(family=socket.AF_INET6 if kind=='ipv6_only' else socket.AF_INET,address=address)]})
    assert discovery.local_address() is None


@pytest.mark.parametrize('options',[None,False,{}, {'enabled':False}])
def test_display_address_for_disabled_discovery_keeps_default_probe(options):
    service=LanDiscovery({'server':{'lan_discovery':options}},lambda:'192.168.0.200',Mock())
    assert service.local_address()=='192.168.0.200'


@pytest.mark.parametrize('interface',[[],{},'',42])
def test_malformed_adapter_option_does_not_break_display_address(discovery,interface):
    discovery.options['interface']=interface
    assert discovery.local_address() is None
    with pytest.raises(ValueError):discovery._validate()
