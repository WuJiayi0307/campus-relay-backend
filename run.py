"""在本机启动所选存储模式的开发服务器。"""
import argparse
import uvicorn


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="校园代领平台开发服务器")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    uvicorn.run("app.asgi:app", host=args.host, port=args.port, workers=1)
