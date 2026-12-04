"""数据库连接池与统一 SQL 访问入口。

所有业务代码都通过 db_cursor / fetch_one / fetch_all / execute / executemany 访问数据库，
连接由进程内连接池复用；连接归还时自动回滚残留事务并 ping 保活，避免并发下反复建连。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from queue import Empty, Full, Queue
from typing import Any, Iterable, cast

import pymysql
from pymysql.cursors import DictCursor

from .config import DB_CONFIG

# 常驻连接数；瞬时并发超过上限时临时新建，用完自动丢弃，不阻塞业务
_POOL_MIN = 4
_POOL_MAX = 16

_pool: Queue | None = None
_init_lock = threading.Lock()


class _PooledConnection:
    """pymysql 连接代理：close() 归还到池，而不是真正断开。"""

    __slots__ = ("_conn", "_pool", "_closed")

    def __init__(self, conn: pymysql.connections.Connection, pool: Queue) -> None:
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_pool", pool)
        object.__setattr__(self, "_closed", False)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def close(self) -> None:
        """归还连接；异常连接丢弃并补一条新连接。"""
        if self._closed:
            return
        object.__setattr__(self, "_closed", True)
        conn = self._conn
        try:
            conn.rollback()          # 清掉可能残留的未提交事务
            conn.ping(reconnect=True)  # 保活，断线自动重连
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            try:
                conn = pymysql.connect(**DB_CONFIG)
            except Exception:
                return
        try:
            self._pool.put_nowait(conn)
        except Full:
            try:
                conn.close()
            except Exception:
                pass


def _migrate_session_tokens(pool: Queue) -> None:
    """一次性把历史明文 token 转成 SHA-256 哈希，已迁移的行自动跳过。

    迁移前后鉴权逻辑完全一致：查询时始终传入 SHA-256(token)，
    因此老客户端手里的明文 token 仍然有效，无需重新登录。
    """
    try:
        conn = pool.get_nowait()
    except Empty:
        conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE user_sessions SET token = SHA2(token, 256) WHERE LENGTH(token) <> 64"
            )
        conn.commit()
    except Exception:
        # 首次部署时 user_sessions 可能还不存在，不影响服务启动
        conn.rollback()
    finally:
        try:
            pool.put_nowait(conn)
        except Full:
            conn.close()


def _ensure_pool() -> Queue:
    global _pool
    if _pool is not None:
        return _pool
    with _init_lock:
        if _pool is None:
            pool: Queue = Queue(maxsize=_POOL_MAX)
            for _ in range(_POOL_MIN):
                pool.put_nowait(pymysql.connect(**DB_CONFIG))
            _pool = pool
            _migrate_session_tokens(pool)
    return _pool


def get_connection() -> pymysql.connections.Connection:
    pool = _ensure_pool()
    try:
        conn = pool.get_nowait()
    except Empty:
        # 池满时不阻塞，临时新建；归还时若池已满会自动关闭丢弃
        conn = pymysql.connect(**DB_CONFIG)
    # 池内连接可能已被 MySQL 按 wait_timeout 断开，取出时必须先探活；
    # ping(reconnect=True) 失败则丢弃并新建，避免把失效连接交给业务 SQL。
    try:
        conn.ping(reconnect=True)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        conn = pymysql.connect(**DB_CONFIG)
    return _PooledConnection(conn, pool)  # type: ignore[return-value]


def _safe_rollback(conn: pymysql.connections.Connection) -> None:
    """连接可能已断，回滚失败不能掩盖原始业务异常。"""
    try:
        conn.rollback()
    except Exception:
        pass


@contextmanager
def db_cursor(dict_cursor: bool = True):
    conn = get_connection()
    cursor = conn.cursor(DictCursor if dict_cursor else None)
    try:
        yield conn, cursor
    except Exception:
        _safe_rollback(conn)
        raise
    else:
        try:
            conn.commit()
        except Exception:
            _safe_rollback(conn)
            raise
    finally:
        try:
            cursor.close()
        except Exception:
            pass
        conn.close()


def fetch_one(sql: str, params: Any | None = None) -> dict[str, Any] | None:
    with db_cursor() as (_, cursor):
        cursor.execute(sql, params)
        return cast(dict[str, Any] | None, cursor.fetchone())


def fetch_all(sql: str, params: Any | None = None) -> list[dict[str, Any]]:
    with db_cursor() as (_, cursor):
        cursor.execute(sql, params)
        return cast(list[dict[str, Any]], list(cursor.fetchall()))


def execute(sql: str, params: Any | None = None) -> int:
    with db_cursor() as (_, cursor):
        affected = cursor.execute(sql, params)
        return 0 if affected is None else int(affected)


def executemany(sql: str, params: Iterable[tuple[Any, ...]]) -> int:
    with db_cursor() as (_, cursor):
        affected = cursor.executemany(sql, params)
        return 0 if affected is None else int(affected)
