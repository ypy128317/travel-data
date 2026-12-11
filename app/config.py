import os
import secrets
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

# 演示支付回调：不再使用所有客户端都知道的固定签名。
# 每次发起支付由后端用该密钥签发一个带过期时间的 HMAC token，
# 只有拿到本次支付响应的客户端才能完成回调。未配置时每个进程随机生成。
DEMO_PAYMENT_SECRET = (
    os.environ.get("DEMO_PAYMENT_SECRET")
    or os.environ.get("DEMO_PAYMENT_SIGNATURE")
    or secrets.token_hex(32)
)

# 短信验证码演示模式：默认不再把验证码回给客户端。
# 仅答辩/本地演示时显式设置 SMS_DEV_CODE_ENABLED=1。
SMS_DEV_CODE_ENABLED = os.environ.get("SMS_DEV_CODE_ENABLED", "0").strip() in {
    "1", "true", "True", "yes", "YES",
}

# 通义千问（DashScope OpenAI 兼容模式）
DASHSCOPE_API_KEY = os.environ.get("DASHSCOPE_API_KEY", "")
DASHSCOPE_BASE_URL = os.environ.get(
    "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
).rstrip("/")
MODEL_NAME = os.environ.get("MODEL_NAME", "qwen-flash")

# 语音识别：标准 DashScope 兼容端点（当前的 MaaS 自定义端点不支持 ASR）
ASR_MODEL = os.environ.get("ASR_MODEL", "qwen3-asr-flash")
ASR_BASE_URL = os.environ.get(
    "ASR_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
).rstrip("/")

# 导游接单平台
GUIDE_DEMO_PASSWORD = os.environ.get("GUIDE_DEMO_PASSWORD", "123456")
GUIDE_PLATFORM_COMMISSION_RATE = os.environ.get(
    "GUIDE_PLATFORM_COMMISSION_RATE", "0.15"
)
ADMIN_SESSION_HOURS = int(os.environ.get("ADMIN_SESSION_HOURS", "12"))
GUIDE_SESSION_HOURS = int(os.environ.get("GUIDE_SESSION_HOURS", "72"))

# 高德地图 Key + 安全密钥（后端注入，不暴露到前端源码）
# JS API 2.0 强制要求 securityJsCode，两个都要配置地图才能加载
AMAP_KEY = os.environ.get("AMAP_KEY", "").strip()
AMAP_SECURITY_CODE = os.environ.get("AMAP_SECURITY_CODE", "").strip()

# 支付宝沙箱支付（电脑网站支付 alipay.trade.page.pay）
# 四项配齐后收银台走真实沙箱；未配齐时前端自动回退到 mock 回调
ALIPAY_ENABLED = os.environ.get("ALIPAY_ENABLED", "0").strip() in {"1", "true", "True"}
ALIPAY_APPID = os.environ.get("ALIPAY_APPID", "").strip()
ALIPAY_PRIVATE_KEY = os.environ.get("ALIPAY_PRIVATE_KEY", "").replace("\\n", "\n").strip()
ALIPAY_PUBLIC_KEY = os.environ.get("ALIPAY_PUBLIC_KEY", "").replace("\\n", "\n").strip()
ALIPAY_GATEWAY = os.environ.get(
    "ALIPAY_GATEWAY", "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
).strip()
# 公网回调地址：有服务器 IP 就直接填 http://101.37.234.52/api/v1/alipay/notify
ALIPAY_NOTIFY_URL = os.environ.get("ALIPAY_NOTIFY_URL", "").strip()
ALIPAY_RETURN_URL = os.environ.get("ALIPAY_RETURN_URL", "").strip()

# 阿里云短信认证服务（PNVS）：个人实名即可开通，免签名/模板审核
# 四项都配齐才会真实发短信，否则页面继续显示 devCode 供演示
ALIYUN_SMS_ACCESS_KEY_ID = os.environ.get("ALIYUN_SMS_ACCESS_KEY_ID", "").strip()
ALIYUN_SMS_ACCESS_KEY_SECRET = os.environ.get("ALIYUN_SMS_ACCESS_KEY_SECRET", "").strip()
ALIYUN_SMS_SIGN_NAME = os.environ.get("ALIYUN_SMS_SIGN_NAME", "").strip()
ALIYUN_SMS_TEMPLATE_CODE = os.environ.get("ALIYUN_SMS_TEMPLATE_CODE", "").strip()
