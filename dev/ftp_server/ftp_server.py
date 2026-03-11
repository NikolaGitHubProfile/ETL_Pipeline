"""Local dev FTP server for testing the ETL pipeline.

Usage:
    python dev/ftp_server/ftp_server.py

Configuration via environment variables (with fallback defaults):
    FTP_DIR   — root directory served by the FTP server
                default: directory of this script
    FTP_USER  — FTP username  (default: testuser)
    FTP_PASS  — FTP password  (default: testpass)
    FTP_PORT  — port number   (default: 21)
"""

import os
from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import ThreadedFTPServer

FTP_USER = os.environ.get("FTP_USER", "testuser")
FTP_PASS = os.environ.get("FTP_PASS", "testpass")
FTP_DIR  = os.environ.get("FTP_DIR", str(Path(__file__).parent))
FTP_PORT = int(os.environ.get("FTP_PORT", "21"))


def start_server():
    authorizer = DummyAuthorizer()
    # perm="elradfmwMT" = all permissions (read, write, delete...)
    authorizer.add_user(FTP_USER, FTP_PASS, FTP_DIR, perm="elradfmwMT")

    handler = FTPHandler
    handler.authorizer = authorizer
    handler.passive_ports = range(60000, 60100)

    server = ThreadedFTPServer(("0.0.0.0", FTP_PORT), handler)
    print(f"FTP server started on port {FTP_PORT}")
    print(f"Host:   127.0.0.1")
    print(f"User:   {FTP_USER}")
    print(f"Folder: {FTP_DIR}")
    print("Stop with Ctrl+C")
    server.serve_forever()


if __name__ == "__main__":
    start_server()
