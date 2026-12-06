import json
import subprocess
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface, IPv4Network, ip_address

LOOPBACK = '127.0.0.1'
PRIVATE_NETWORKS = tuple(IPv4Network(cidr) for cidr in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


@dataclass(frozen=True)
class LanInterface:
    index: int
    name: str
    ipv4: IPv4Interface

    @property
    def host(self) -> str:
        return str(self.ipv4.ip)

    @property
    def label(self) -> str:
        return f'{self.name} · {self.ipv4}'


def discover_interfaces() -> list[LanInterface]:
    # Windows identifies the physical adapter separately from its assigned IPv4 addresses.
    script = r'''
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $adapters = @{}
    Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | ForEach-Object { $adapters[[int]$_.ifIndex] = $_.Name }
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
      Where-Object { $adapters.ContainsKey([int]$_.InterfaceIndex) -and !$_.SkipAsSource } |
      Sort-Object InterfaceIndex, IPAddress | ForEach-Object {
        @{index=$_.InterfaceIndex;name=$adapters[[int]$_.InterfaceIndex];ip=$_.IPAddress;prefix=$_.PrefixLength}
      })
    ConvertTo-Json -InputObject $addresses -Compress
    '''
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, encoding='utf-8-sig', timeout=8, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    interfaces = []
    for row in json.loads(result.stdout):
        address = IPv4Interface(f'{row["ip"]}/{row["prefix"]}')
        # Reject APIPA, CGNAT, public addresses and prefixes spanning beyond a private block.
        if address.network.prefixlen < 31 and address.ip in (address.network.network_address, address.network.broadcast_address):
            continue
        if any(address.network.subnet_of(network) for network in PRIVATE_NETWORKS):
            interfaces.append(LanInterface(row['index'], row['name'], address))
    return interfaces


def allowed_peer(peer: str, lan: LanInterface | None) -> bool:
    try:
        source = ip_address(peer)
    except ValueError:
        return False
    return source == IPv4Address(LOOPBACK) or bool(lan and source in lan.ipv4.network)
