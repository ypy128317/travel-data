import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DB_CONFIG = {
    "host": os.environ["DB_HOST"],
    "port": int(os.environ["DB_PORT"]),
    "user": os.environ["DB_USER"],
    "password": os.environ["DB_PASSWORD"],
    "database": os.environ["DB_NAME"],
    "charset": "utf8mb4",
    "autocommit": False,
}

APP_PORT = int(os.environ["APP_PORT"])
DEMO_PAYMENT_SIGNATURE = os.environ.get("DEMO_PAYMENT_SIGNATURE", "mock-payment-signature")

# 通义千问（DashScope OpenAI 兼容模式）
DASHSCOPE_API_KEY = os.environ.get("DASHSCOPE_API_KEY", "")
DASHSCOPE_BASE_URL = os.environ.get(
    "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
).rstrip("/")
MODEL_NAME = os.environ.get("MODEL_NAME", "qwen-flash")

# 高德地图 Key + 安全密钥（后端注入，不暴露到前端源码）
# JS API 2.0 强制要求 securityJsCode，两个都要配置地图才能加载
AMAP_KEY = os.environ.get("AMAP_KEY", "").strip()
AMAP_SECURITY_CODE = os.environ.get("AMAP_SECURITY_CODE", "").strip()

# 阿里云短信认证服务（PNVS）：个人实名即可开通，免签名/模板审核
# 四项都配齐才会真实发短信，否则页面继续显示 devCode 供演示
ALIYUN_SMS_ACCESS_KEY_ID = os.environ.get("ALIYUN_SMS_ACCESS_KEY_ID", "").strip()
ALIYUN_SMS_ACCESS_KEY_SECRET = os.environ.get("ALIYUN_SMS_ACCESS_KEY_SECRET", "").strip()
ALIYUN_SMS_SIGN_NAME = os.environ.get("ALIYUN_SMS_SIGN_NAME", "").strip()
ALIYUN_SMS_TEMPLATE_CODE = os.environ.get("ALIYUN_SMS_TEMPLATE_CODE", "").strip()
