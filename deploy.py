"""旅游数据平台 · 一键部署到云服务器（101.37.234.52）。

前置：已配置 SSH 免密（见 setup_sshkey.py，配置一次即可）。
用法：
    python deploy.py             # 全量：前端 + 后端（重建镜像）
    python deploy.py --frontend  # 只传前端（改 html/js 后用，秒级生效，不重启容器）
    python deploy.py --verify    # 只做公网验证

原理：前端 static 是 docker 挂载卷，覆盖文件后刷新浏览器即生效；
      后端 .py 打进镜像，改动后需 up -d --build 重建 backend 容器。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "root@101.37.234.52"
REMOTE_DIR = "/opt/travel-data"
PUBLIC_URL = "http://101.37.234.52"

# 前端：本地相对路径 -> 服务器相对路径（static 为挂载卷）
FRONTEND_FILES = [
    ("app/static/index.html", "static/index.html"),
    ("app/static/app.js", "static/app.js"),
    ("app/static/map_template.html", "static/map_template.html"),
    ("app/static/admin.html", "static/admin.html"),
    ("app/static/admin.js", "static/admin.js"),
    ("app/static/guide.html", "static/guide.html"),
    ("app/static/guide.js", "static/guide.js"),
    ("app/static/notify.js", "static/notify.js"),
    ("app/static/scenic-images.js", "static/scenic-images.js"),
]
FRONTEND_DIRS = [
    ("app/static/images", "static/images"),
]
# 后端：打进镜像的 Python 源码（改动才需要重建）
BACKEND_FILES = [
    ("app/errors.py", "app/errors.py"),
    ("app/utils.py", "app/utils.py"),
    ("app/routers/ai.py", "app/routers/ai.py"),
    ("app/routers/agent.py", "app/routers/agent.py"),
    ("app/agents/__init__.py", "app/agents/__init__.py"),
    ("app/agents/state.py", "app/agents/state.py"),
    ("app/agents/tools.py", "app/agents/tools.py"),
    ("app/agents/nodes.py", "app/agents/nodes.py"),
    ("app/agents/workflow.py", "app/agents/workflow.py"),
    ("app/agents/mcp_server.py", "app/agents/mcp_server.py"),
    ("app/routers/auth.py", "app/routers/auth.py"),
    ("app/routers/guides.py", "app/routers/guides.py"),
    ("app/routers/guide_portal.py", "app/routers/guide_portal.py"),
    ("app/routers/guide_chat.py", "app/routers/guide_chat.py"),
    ("app/routers/alipay.py", "app/routers/alipay.py"),
    ("app/alipay_service.py", "app/alipay_service.py"),
    ("app/routers/orders.py", "app/routers/orders.py"),
    ("app/routers/users.py", "app/routers/users.py"),
    ("app/routers/refunds.py", "app/routers/refunds.py"),
    ("app/routers/admin.py", "app/routers/admin.py"),
    ("app/routers/notifications.py", "app/routers/notifications.py"),
    ("app/routers/coupons.py", "app/routers/coupons.py"),
    ("app/routers/products.py", "app/routers/products.py"),
    ("app/notification_service.py", "app/notification_service.py"),
    ("app/guide_dispatch_service.py", "app/guide_dispatch_service.py"),
    ("app/guide_chat_service.py", "app/guide_chat_service.py"),
    ("app/dependencies.py", "app/dependencies.py"),
    ("app/security.py", "app/security.py"),
    ("app/main.py", "app/main.py"),
    ("app/knowledge.py", "app/knowledge.py"),
    ("app/config.py", "app/config.py"),
    ("app/database.py", "app/database.py"),
]

# 构建/编排配置：改依赖或 compose 环境变量时必须带上，否则服务器用旧配置重建
BUILD_FILES = [
    ("requirements.txt", "requirements.txt"),
    ("pyproject.toml", "pyproject.toml"),
    ("docker-compose.cloud.yml", "docker-compose.cloud.yml"),
    ("sql/migrations/auth_rbac_upgrade.sql", "sql/migrations/auth_rbac_upgrade.sql"),
    ("sql/migrations/alipay_refund_upgrade.sql", "sql/migrations/alipay_refund_upgrade.sql"),
    ("sql/migrations/notification_upgrade.sql", "sql/migrations/notification_upgrade.sql"),
    ("sql/migrations/guide_review_upgrade.sql", "sql/migrations/guide_review_upgrade.sql"),
    ("sql/migrations/coupon_validity_extend.sql", "sql/migrations/coupon_validity_extend.sql"),
    ("sql/migrations/review_photos_upgrade.sql", "sql/migrations/review_photos_upgrade.sql"),
    ("sql/migrations/guide_review_baseline.sql", "sql/migrations/guide_review_baseline.sql"),
]

SSH_OPTS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=10",
    "-o", "ServerAliveCountMax=3",
    "-o", "ConnectionAttempts=2",
    "-o", "StrictHostKeyChecking=accept-new",
]


def run(cmd: list[str], *, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess:
    if capture:
        return subprocess.run(cmd, text=True, capture_output=True)
    return subprocess.run(cmd, check=check)


def ssh(remote_cmd: str, *, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess:
    return run(["ssh", *SSH_OPTS, HOST, remote_cmd], capture=capture, check=check)


def step(msg: str) -> None:
    print("\n" + "=" * 60 + "\n" + msg + "\n" + "=" * 60, flush=True)


def check_ssh() -> bool:
    r = ssh("echo OK", capture=True)
    return r.returncode == 0 and "OK" in (r.stdout or "")


def upload(files: list[tuple[str, str]], label: str) -> int:
    n = 0
    for local_rel, remote_rel in files:
        local = ROOT / local_rel
        if not local.exists():
            print(f"  [跳过] 本地不存在: {local_rel}")
            continue
        remote = f"{REMOTE_DIR}/{remote_rel}"
        # 确保远端目录存在
        ssh(f"mkdir -p $(dirname {remote})", capture=True)
        r = run(["scp", *SSH_OPTS, str(local), f"{HOST}:{remote}"], capture=True)
        if r.returncode == 0:
            size = local.stat().st_size
            print(f"  [OK] {local_rel}  ->  {remote_rel}  ({size} bytes)")
            n += 1
        else:
            print(f"  [失败] {local_rel}: {(r.stderr or '').strip()}")
    print(f"{label}：成功上传 {n} 个文件")
    return n


def upload_directories(
    directories: list[tuple[str, str]],
    label: str,
) -> int:
    uploaded = 0
    for local_rel, remote_rel in directories:
        local = ROOT / local_rel
        if not local.exists():
            print(f"  [跳过] 本地目录不存在: {local_rel}")
            continue
        remote_parent = f"{REMOTE_DIR}/{Path(remote_rel).parent.as_posix()}"
        ssh(f"mkdir -p {remote_parent}", capture=True)
        result = run(
            [
                "scp",
                *SSH_OPTS,
                "-r",
                str(local),
                f"{HOST}:{remote_parent}/",
            ],
            capture=True,
        )
        if result.returncode == 0:
            print(f"  [OK] {local_rel} -> {remote_parent}/")
            uploaded += 1
        else:
            print(f"  [失败] {local_rel}: {(result.stderr or '').strip()}")
    print(f"{label}：成功上传 {uploaded} 个目录")
    return uploaded


def rebuild_backend() -> bool:
    step("4/5 重建并重启后端容器（这一步约 30-60 秒）")
    # 只重建 backend，不动 mysql，避免数据卷风险
    r = ssh(
        f"cd {REMOTE_DIR} && docker compose -f docker-compose.cloud.yml up -d --build backend",
        capture=True,
    )
    print((r.stdout or "").strip()[-1500:])
    if r.returncode != 0:
        print("构建输出(错误):", (r.stderr or "").strip()[-1500:])
        return False
    return True


def migrate_auth_database() -> bool:
    step("3/5 执行数据库升级（登录权限 + 支付宝退款 + 通知中心）")
    for migration in ("auth_rbac_upgrade.sql", "alipay_refund_upgrade.sql", "notification_upgrade.sql", "guide_review_upgrade.sql", "coupon_validity_extend.sql", "review_photos_upgrade.sql", "guide_review_baseline.sql"):
        r = ssh(
            "cd /opt/travel-data && "
            "docker compose -f docker-compose.cloud.yml exec -T mysql "
            "sh -c 'mysql -uroot -p\"$MYSQL_ROOT_PASSWORD\" "
            "--default-character-set=utf8mb4 travel' "
            f"< sql/migrations/{migration}",
            capture=True,
        )
        if r.returncode != 0:
            print(f"数据库升级失败（{migration}）：")
            print((r.stderr or r.stdout or "").strip()[-2000:])
            return False
        print(f"  [OK] {migration}")
    verify = ssh(
        "cd /opt/travel-data && "
        "docker compose -f docker-compose.cloud.yml exec -T mysql "
        "sh -c 'mysql -uroot -p\"$MYSQL_ROOT_PASSWORD\" -N -e "
        "\"SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema='\\''travel'\\'' "
        "AND table_name IN ('\\''admin_accounts'\\'', '\\''auth_sessions'\\'', "
        "'\\''auth_login_audit'\\'');\"'",
        capture=True,
    )
    count = (verify.stdout or "").strip()
    if verify.returncode != 0 or count != "3":
        print(f"数据库升级验证失败，权限表数量：{count or '未知'}")
        print((verify.stderr or verify.stdout or "").strip()[-2000:])
        return False
    print("登录权限表验证通过 ✓")
    # 通知中心表校验
    noti = ssh(
        "cd /opt/travel-data && "
        "docker compose -f docker-compose.cloud.yml exec -T mysql "
        "sh -c 'mysql -uroot -p\"$MYSQL_ROOT_PASSWORD\" -N -e "
        "\"SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema='\\''travel'\\'' AND table_name='\\''notifications'\\'';\"'",
        capture=True,
    )
    if (noti.stdout or "").strip() != "1":
        print("通知中心表验证失败，迁移未生效")
        return False
    print("通知中心表验证通过 ✓")
    return True


def wait_healthy(timeout: int = 90) -> bool:
    step("5/5 等待容器健康 + 公网验证")
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = ssh(
            "docker ps --filter name=travel-backend --format '{{.Status}}'",
            capture=True,
        )
        status = (r.stdout or "").strip()
        if "Up" in status and "unhealthy" not in status:
            print(f"  容器状态: {status}")
            break
        print(f"  容器状态: {status or '启动中…'}")
        time.sleep(5)
    # 公网验证
    checks = [
        ("首页", "/"),
        ("前端JS", "/app.js"),
        ("地图页", "/map"),
        ("城市接口", "/api/meta/cities"),
    ]
    all_ok = True
    for name, path in checks:
        r = ssh(
            f"curl -s -o /dev/null -w '%{{http_code}}' --max-time 8 {PUBLIC_URL}{path}",
            capture=True,
        )
        code = (r.stdout or "").strip()
        ok = code == "200"
        all_ok = all_ok and ok
        print(f"  [{'OK' if ok else 'FAIL'}] {name:8s} {path:20s} HTTP {code}")
    return all_ok


def verify_only() -> bool:
    step("公网验证")
    r = ssh("docker ps --format '{{.Names}}  {{.Status}}'", capture=True)
    print((r.stdout or "").strip())
    checks = [("首页", "/"), ("前端JS", "/app.js"), ("地图页", "/map"), ("城市接口", "/api/meta/cities")]
    all_ok = True
    for name, path in checks:
        r = ssh(f"curl -s -o /dev/null -w '%{{http_code}}' --max-time 8 {PUBLIC_URL}{path}", capture=True)
        code = (r.stdout or "").strip()
        ok = code == "200"
        all_ok = all_ok and ok
        print(f"  [{'OK' if ok else 'FAIL'}] {name:8s} {path:20s} HTTP {code}")
    return all_ok


def main() -> int:
    ap = argparse.ArgumentParser(description="一键部署旅游平台到云服务器")
    ap.add_argument("--frontend", action="store_true", help="只部署前端（秒级，不重启后端）")
    ap.add_argument("--verify", action="store_true", help="只做公网验证")
    args = ap.parse_args()

    step("旅游数据平台 · 一键部署")
    print(f"服务器: {HOST}    公网: {PUBLIC_URL}")
    if not check_ssh():
        print("\n[错误] SSH 免密未配置或连不上服务器。")
        print("请先运行: python setup_sshkey.py <服务器密码>  （只需一次）")
        return 2
    print("SSH 免密连接正常 ✓")

    if args.verify:
        ok = verify_only()
        print("\n" + ("✓ 验证全部通过" if ok else "✗ 部分接口异常"))
        return 0 if ok else 1

    if args.frontend:
        step("1/2 上传前端（挂载卷，刷新即生效）")
        upload(FRONTEND_FILES, "前端")
        upload_directories(FRONTEND_DIRS, "前端图片")
        step("2/2 验证")
        ok = verify_only()
        print("\n" + ("✓ 前端已生效，验证通过" if ok else "✗ 验证异常"))
        return 0 if ok else 1

    # 全量部署
    step("1/5 上传前端（挂载卷，刷新即生效）")
    upload(FRONTEND_FILES, "前端")
    upload_directories(FRONTEND_DIRS, "前端图片")
    step("2/5 上传后端 Python 源码 + 构建配置")
    upload(BACKEND_FILES, "后端")
    upload(BUILD_FILES, "构建配置")
    if not migrate_auth_database():
        print("\n✗ 数据库升级未通过，已停止部署，后端代码没有更新")
        return 1
    if not rebuild_backend():
        print("\n✗ 后端构建失败，请查看上面的错误输出")
        return 1
    ok = wait_healthy()
    print("\n" + ("=" * 60))
    print("✓ 部署完成！打开 " + PUBLIC_URL + " 查看" if ok else "✗ 部署完成但部分验证未通过，请检查")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
