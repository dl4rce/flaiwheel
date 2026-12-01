"""Docker probe using verified TLS (no certificate-verification bypass)."""
import ssl
from urllib.parse import urlsplit
from urllib.request import urlopen

from .config import Config


def main():
    config = Config.load()
    if config.connection_mode == "remote":
        url = urlsplit(config.external_web_url)
        context = ssl.create_default_context()
        if config.sse_tls_auto and not config.sse_tls_configured:
            context.load_verify_locations(str(config.sse_tls_dir_resolved / "ca.pem"))
        else:
            # Trust the configured leaf for the local process probe, while still
            # checking its SAN/expiry. External clients need their own CA trust.
            context.load_verify_locations(config.sse_tls_certfile)
            context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        # Connect inside the container; validate against the canonical hostname.
        import http.client
        connection = http.client.HTTPSConnection("127.0.0.1", config.web_port,
                                               context=context, timeout=4)
        import socket
        sock = socket.create_connection(("127.0.0.1", config.web_port), timeout=4)
        connection.sock = context.wrap_socket(sock, server_hostname=url.hostname)
        try:
            connection.request("GET", "/health", headers={"Host": url.netloc})
            if connection.getresponse().status != 200:
                raise SystemExit(1)
        finally:
            connection.close()
    else:
        with urlopen(f"http://127.0.0.1:{config.web_port}/health", timeout=4) as response:
            if response.status != 200:
                raise SystemExit(1)


if __name__ == "__main__":
    main()
