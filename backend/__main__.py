import os
from ipaddress import ip_network
from pathlib import Path

import uvicorn
from dotenv import load_dotenv


def trusted_proxies(setting):
    entries = [value.strip() for value in setting.split(",") if value.strip()]
    for value in entries:
        network = ip_network(value, strict=False)
        if network.prefixlen == 0:
            raise ValueError("AUTH_TRUSTED_PROXIES must contain specific IP addresses or CIDRs")
    return ",".join(entries)


if __name__ == "__main__":
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    server = uvicorn.Server(
        uvicorn.Config(
            "backend.main:app",
            host=os.getenv("API_HOST", "127.0.0.1"),
            port=int(os.getenv("API_PORT", "8000")),
            access_log=False,
            forwarded_allow_ips=trusted_proxies(os.getenv("AUTH_TRUSTED_PROXIES", "")),
        )
    )
    server.run()
