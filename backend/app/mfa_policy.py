"""OTP requirements and explicitly trusted client-network exceptions."""

from ipaddress import ip_address, ip_network

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator
from sqlalchemy import select


class MfaPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    required_for_all: bool = False
    user_ids: list[PositiveInt] = Field(default_factory=list, max_length=10000)
    group_ids: list[PositiveInt] = Field(default_factory=list, max_length=1000)
    allow_local_network: bool = False
    local_networks: list[str] = Field(default_factory=list, max_length=64)
    trusted_proxies: list[str] = Field(default_factory=list, max_length=64)

    @field_validator("user_ids", "group_ids")
    @classmethod
    def unique_ids(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Benutzer und Gruppen dürfen nicht mehrfach ausgewählt werden.")
        return values

    @field_validator("local_networks", "trusted_proxies")
    @classmethod
    def networks(cls, values):
        result = []
        for value in values:
            if "%" in value:
                raise ValueError("IP-Netze müssen ohne Schnittstellenkennung angegeben werden.")
            network = ip_network(value.strip(), strict=True)
            if network.prefixlen == 0 or network.network_address.is_unspecified or network.is_multicast:
                raise ValueError("Unbegrenzte, unspezifizierte und Multicast-Netze sind nicht erlaubt.")
            result.append(str(network))
        if len(result) != len(set(result)):
            raise ValueError("IP-Netze dürfen nicht mehrfach angegeben werden.")
        return result

    @model_validator(mode="after")
    def local_configuration(self):
        if self.allow_local_network and not self.local_networks:
            raise ValueError("Für die lokale Ausnahme mindestens ein lokales IP-Netz angeben.")
        return self


def policy(m, db):
    return MfaPolicy(**m.read_setting(db, "mfa_policy", {}))


def address(value):
    if "%" in value:
        raise ValueError("Schnittstellenkennung nicht unterstützt.")
    parsed = ip_address(value)
    return parsed.ipv4_mapped if parsed.version == 6 and parsed.ipv4_mapped else parsed


def client_address(request, rules):
    if not request or not request.client or "forwarded" in request.headers:
        return None
    try:
        peer = address(request.client.host)
        proxies = [ip_network(value) for value in rules.trusted_proxies]
        trusted = lambda value: any(value in network for network in proxies)
        forwarded = request.headers.getlist("x-forwarded-for")
        if not trusted(peer):
            return None if forwarded else peer
        if len(forwarded) != 1:
            return None
        chain = forwarded[0].split(",")
        if not chain or len(chain) > 16:
            return None
        parsed = [address(value.strip()) for value in chain]
        for previous in reversed(parsed):
            if not trusted(peer):
                return peer
            peer = previous
        return None if trusted(peer) else peer
    except ValueError:
        return None


def local_exempt(m, db, user, request):
    if user.role == "admin":
        return False
    rules = policy(m, db)
    if not rules.allow_local_network:
        return False
    client = client_address(request, rules)
    return client is not None and any(client in ip_network(value) for value in rules.local_networks)


def required(m, db, user):
    if m.require_admin_mfa(user):
        return True
    rules = policy(m, db)
    if rules.required_for_all or user.id in rules.user_ids:
        return True
    if not rules.group_ids:
        return False
    return any(user.id in group.user_ids for group in db.scalars(
        select(m.UserGroup).where(m.UserGroup.id.in_(rules.group_ids))))
