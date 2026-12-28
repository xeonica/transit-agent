import argparse

from .server import http_app, server

a = argparse.ArgumentParser(prog="transit", description="대중교통 MCP 서버")
a.add_argument("--stdio", action="store_true")
a.add_argument("--host", default="127.0.0.1")
a.add_argument("--port", type=int, default=8010)
o = a.parse_args()
if o.stdio:
    server.run("stdio")
else:
    import uvicorn
    uvicorn.run(http_app(), host=o.host, port=o.port, access_log=False)  # 주소의 ?token= 이 기록에 남지 않게
