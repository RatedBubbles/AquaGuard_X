"""兼容入口：把 FastAPI 应用暴露为 ``main:app``。

自动部署脚本对 Python/FastAPI 项目的默认启动命令是
``uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}``，
而本项目真正的应用对象在 ``app.py`` 里。这里只做一次 re-export，
不改变原有 ``python app.py`` 的启动方式。
"""

from app import app

__all__ = ["app"]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8801)
