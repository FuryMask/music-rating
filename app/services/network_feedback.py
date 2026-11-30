"""Common hint for connection failures shown to desktop users."""


def with_vpn_hint(message: str) -> str:
    hint = "Возможно требуется VPN"
    return message if hint in message else f"{message} {hint}."
