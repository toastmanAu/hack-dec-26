"""Load and check the service's config file. Secrets stay in their own files; the
config only names them, so it is safe to keep in git."""
import dataclasses
import json
import os
import re
import stat
import urllib.parse

MAX_UNLOCK_S = 14400
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_PRODUCT_ID = re.compile(r"[a-z0-9_-]{1,32}\Z")
_PLUG_NAME = re.compile(r"[a-z0-9]{1,16}\Z")
_REQUIRED = ("plugs_file", "plugs", "dongle", "fnn_url", "fnn_token_file", "ledger",
             "listen_host", "listen_port", "static_dir", "products")


class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Config:
    plugs: dict             # name -> {"radio_id": int, "mac": bytes, "key": bytes}
    products: dict          # id -> {"label": str, "seconds": int, "amount_shannons": int}
    dongle_path: str
    fnn_url: str
    fnn_token: str = dataclasses.field(repr=False)
    ledger_path: str = ""
    listen_host: str = "127.0.0.1"
    listen_port: int = 0
    static_dir: str = ""
    require_clock_sync: bool = True
    sales_off_file: str = None
    operator_port: int = None      # None: no operator screen listener
    board_sockets: tuple = ()      # every socket on the board, sold or not, in display order


def _is_int(value) -> bool:
    return type(value) is int       # bool is an int subclass: not accepted


def _read_private(path: str) -> str:
    """Read a secrets file, refusing one that anyone but its owner can open."""
    try:
        with open(path) as f:
            if stat.S_IMODE(os.fstat(f.fileno()).st_mode) & 0o077:
                raise ConfigError(f"{path}: permissions too open, run chmod 600")
            return f.read()
    except OSError as err:
        raise ConfigError(f"{path}: {err.strerror}") from err


def _plugs(path: str, enabled) -> dict:
    try:
        provisioned = json.loads(_read_private(path))["plugs"]
    except (ValueError, KeyError, TypeError) as err:
        raise ConfigError(f"{path}: not a plugs file") from err
    if not isinstance(enabled, list) or not enabled:
        raise ConfigError("plugs: list at least one plug to sell")
    out = {}
    for name in enabled:
        try:
            entry = provisioned[name]
            mac = bytes.fromhex(entry["mac"].replace(":", ""))
            key = bytes.fromhex(entry["key"])
            radio_id = entry["radio_id"]
            if len(mac) != 6 or len(key) != 32 or not _is_int(radio_id) or not 0 < radio_id < 65536:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise ConfigError(f"plug {name!r}: missing or malformed in {path}") from err
        out[name] = {"radio_id": radio_id, "mac": mac, "key": key}
    return out


def _products(table) -> dict:
    if not isinstance(table, dict) or not table:
        raise ConfigError("products: need at least one product")
    for pid, p in table.items():
        ok = (_PRODUCT_ID.match(pid) and isinstance(p, dict)
              and isinstance(p.get("label"), str) and 0 < len(p["label"]) <= 40
              and _is_int(p.get("seconds")) and 0 < p["seconds"] <= MAX_UNLOCK_S
              and _is_int(p.get("amount_shannons")) and p["amount_shannons"] > 0)
        if not ok:
            raise ConfigError(f"product {pid!r}: needs a label, seconds 1..{MAX_UNLOCK_S} "
                              "and a positive amount_shannons")
    return table


def _operator_port(raw: dict):
    """The operator screen shows channel balances, so its listener is loopback only and
    has no host setting at all."""
    if "operator_host" in raw:
        raise ConfigError("operator_host: not a setting, the operator screen is always 127.0.0.1")
    if "operator_port" not in raw:
        return None
    port = raw["operator_port"]
    if not _is_int(port) or not 0 < port < 65536 or port == raw["listen_port"]:
        raise ConfigError("operator_port: must be 1..65535 and not the listen_port")
    return port


def _board(raw: dict, sold) -> tuple:
    if "board_sockets" not in raw:
        return tuple(sorted(sold))
    board = raw["board_sockets"]
    ok = (isinstance(board, list) and len(set(map(str, board))) == len(board)
          and all(isinstance(name, str) and _PLUG_NAME.match(name) for name in board)
          and set(sold) <= set(board))
    if not ok:
        raise ConfigError("board_sockets: list each socket name once, including every plug sold")
    return tuple(board)


def _local_url(url) -> str:
    """The fnn RPC carries a bearer token and can move funds: loopback only."""
    try:
        parts = urllib.parse.urlsplit(url)
        local = parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS and not parts.username
    except (ValueError, AttributeError, TypeError):
        local = False
    if not local:
        raise ConfigError("fnn_url: must be http:// on this machine (127.0.0.1)")
    return url


def _token(text: str, path: str) -> str:
    """Either the bare token, or a TOKEN=<value> line among comments and other keys."""
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not line.startswith("#")]
    tagged = [line[len("TOKEN="):].strip() for line in lines if line.startswith("TOKEN=")]
    if len(tagged) == 1 and tagged[0]:
        return tagged[0]
    if len(lines) == 1 and not tagged and "=" not in lines[0][:16]:
        return lines[0]
    raise ConfigError(f"{path}: expected one token, or one TOKEN=<value> line")


def load(path: str) -> Config:
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError) as err:
        raise ConfigError(f"{path}: {err}") from err
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: must be a JSON object")
    for key in _REQUIRED:
        if key not in raw:
            raise ConfigError(f"{path}: missing {key!r}")
    base = os.path.dirname(os.path.abspath(path))

    def beside(name):
        if not isinstance(name, str) or not name:
            raise ConfigError(f"{path}: bad path {name!r}")
        return os.path.join(base, os.path.expanduser(name))

    token_path = beside(raw["fnn_token_file"])
    token = _token(_read_private(token_path), token_path)
    if not _is_int(raw["listen_port"]) or not 0 < raw["listen_port"] < 65536:
        raise ConfigError("listen_port: must be 1..65535")
    off = raw.get("sales_off_file")
    plugs = _plugs(beside(raw["plugs_file"]), raw["plugs"])
    return Config(
        plugs=plugs,
        products=_products(raw["products"]),
        dongle_path=str(raw["dongle"]),
        fnn_url=_local_url(raw["fnn_url"]),
        fnn_token=token,
        ledger_path=beside(raw["ledger"]),
        listen_host=str(raw["listen_host"]),
        listen_port=raw["listen_port"],
        static_dir=beside(raw["static_dir"]),
        require_clock_sync=raw.get("require_clock_sync", True) is not False,
        sales_off_file=beside(off) if off else None,
        operator_port=_operator_port(raw),
        board_sockets=_board(raw, plugs),
    )
