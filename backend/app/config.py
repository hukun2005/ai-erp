from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# 源码运行时数据放项目目录；被打包成桌面应用后安装目录只读，
# 数据统一由 Electron 通过 AI_ERP_DATA_DIR 指到 %APPDATA%\AI-ERP\data。
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    RESOURCE_DIR = BASE_DIR

DATA_DIR = Path(os.getenv("AI_ERP_DATA_DIR") or BASE_DIR).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
load_dotenv(DATA_DIR / ".env")
if DATA_DIR != BASE_DIR:
    load_dotenv(BASE_DIR / ".env")

# 信用额度管控策略：off=不检查，warn=只在响应里提示，block=超额直接拦截确认出库
CREDIT_POLICIES = ("off", "warn", "block")


class Settings:
    """全局配置，优先读取 .env 环境变量。"""

    APP_NAME: str = "AI-ERP 智能管理系统"
    VERSION: str = "0.8.8"
    # 运行环境：development/test=开发测试（默认，允许 SQLite）；production=正式生产（强制 PostgreSQL）
    APP_ENV: str = (os.getenv("APP_ENV", "development") or "development").strip().lower()
    IS_PRODUCTION: bool = APP_ENV in ("production", "prod")
    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-secret-key-please-change-in-production")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "720"))
    DATABASE_URL: str = (os.getenv("DATABASE_URL", "") or "").strip() or f"sqlite:///{DATA_DIR / 'erp.db'}"
    # 连接池：100 并发读目标下，默认 5+10 会直接排队超时。
    # SQLite 文件库按 100 并发配置；PostgreSQL 等共享数据库保守一些，按部署连接上限调整。
    # PostgreSQL 默认 10 + 20 = 最多 30 个连接，禁止无限放大连接数。
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "10"))
    DB_MAX_OVERFLOW: int = int(
        os.getenv("DB_MAX_OVERFLOW", "90" if DATABASE_URL.startswith("sqlite") else "20")
    )
    DB_POOL_TIMEOUT: int = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    # PostgreSQL 连接健康检查与回收：避免网络抖动/数据库重启后拿到失效连接
    DB_POOL_RECYCLE: int = int(os.getenv("DB_POOL_RECYCLE", "1800"))
    DB_POOL_PRE_PING: bool = os.getenv("DB_POOL_PRE_PING", "1") not in ("0", "false", "False", "")
    DB_CONNECT_TIMEOUT: int = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))
    # PostgreSQL 客户端工具目录（pg_dump/pg_restore/psql），留空时从 PATH 查找
    PG_BIN_DIR: str = os.getenv("PG_BIN_DIR", "")
    PG_BACKUP_KEEP_DAYS: int = int(os.getenv("PG_BACKUP_KEEP_DAYS", "30"))
    BACKUP_DIR: Path = Path(os.getenv("BACKUP_DIR", str(DATA_DIR / "backups")))

    # 大模型配置：留空时系统自动降级为内置规则引擎
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "gpt-4o-mini")

    # 问答链路调优参数：轮次、超时、采样与工具结果预算都放 .env，部署时改配置不改代码
    LLM_TIMEOUT_SECONDS: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    LLM_MAX_TOOL_ROUNDS: int = int(os.getenv("LLM_MAX_TOOL_ROUNDS", "6"))
    LLM_MAX_TOOL_CALLS: int = int(os.getenv("LLM_MAX_TOOL_CALLS", "12"))
    LLM_TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    LLM_MAX_HISTORY: int = int(os.getenv("LLM_MAX_HISTORY", "8"))
    LLM_TOOL_RESULT_CHARS: int = int(os.getenv("LLM_TOOL_RESULT_CHARS", "6000"))

    # 视觉模型（入库单照片识别）：默认复用大模型端点与 Key
    # 智谱端点用 GLM-4V-Flash；其他厂商复用 LLM_MODEL，前提是该模型支持图片输入
    VISION_API_KEY: str = os.getenv("VISION_API_KEY", "") or LLM_API_KEY
    VISION_BASE_URL: str = os.getenv("VISION_BASE_URL", "") or LLM_BASE_URL
    VISION_MODEL: str = os.getenv("VISION_MODEL", "") or (
        "glm-4v-flash" if "bigmodel.cn" in VISION_BASE_URL else LLM_MODEL
    )
    VISION_TIMEOUT_SECONDS: float = float(os.getenv("VISION_TIMEOUT_SECONDS", "60"))
    # 识别前先在本地压缩：手机原图直接上传又慢又容易超限，最长边 2000 已足够看清单据小字
    VISION_MAX_EDGE: int = int(os.getenv("VISION_MAX_EDGE", "2000"))
    VISION_JPEG_QUALITY: int = int(os.getenv("VISION_JPEG_QUALITY", "88"))
    # 一次识别最多合并几页（多页送货单）
    VISION_MAX_PAGES: int = int(os.getenv("VISION_MAX_PAGES", "5"))

    UPLOAD_DIR: Path = Path(os.getenv("UPLOAD_DIR", str(DATA_DIR / "uploads")))
    MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "10"))
    # 文件访问会话 Cookie 是否仅限 HTTPS 发送；HTTPS 反向代理部署时置 1
    UPLOAD_COOKIE_SECURE: bool = os.getenv("UPLOAD_COOKIE_SECURE", "0") not in ("0", "false", "False", "")

    # 智能文档导入：解析资源限制，避免超大文件拖垮桌面端
    DOC_IMPORT_MAX_MB: int = int(os.getenv("DOC_IMPORT_MAX_MB", "20"))
    DOC_IMPORT_MAX_FILES: int = int(os.getenv("DOC_IMPORT_MAX_FILES", "10"))
    DOC_IMPORT_MAX_ROWS: int = int(os.getenv("DOC_IMPORT_MAX_ROWS", "5000"))
    DOC_IMPORT_MAX_COLS: int = int(os.getenv("DOC_IMPORT_MAX_COLS", "200"))
    DOC_IMPORT_MAX_SHEETS: int = int(os.getenv("DOC_IMPORT_MAX_SHEETS", "30"))
    # 单个 zip 解压后的总字节上限：防 zip 解压炸弹
    DOC_IMPORT_MAX_UNZIPPED_MB: int = int(os.getenv("DOC_IMPORT_MAX_UNZIPPED_MB", "100"))
    # 旧版 .doc 转换器：默认自动查找 LibreOffice 的 soffice，也可显式指定路径
    DOC_CONVERTER: str = os.getenv("DOC_CONVERTER", "")
    # 低置信度字段是否允许提交（默认不允许，必须人工确认）
    DOC_IMPORT_ALLOW_LOW_CONFIDENCE: bool = os.getenv(
        "DOC_IMPORT_ALLOW_LOW_CONFIDENCE", "0"
    ) not in ("0", "false", "False", "")

    # 桌面版由后端直接托管前端静态文件：Electron 只需访问一个地址，无需额外 Web 服务
    FRONTEND_DIR: Path = Path(os.getenv("FRONTEND_DIR", str(RESOURCE_DIR / "web")))

    CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # 飞书自定义机器人：填入 Webhook 地址即可向管理层群推送消息
    FEISHU_WEBHOOK_URL: str = os.getenv("FEISHU_WEBHOOK_URL", "")
    FEISHU_SECRET: str = os.getenv("FEISHU_SECRET", "")
    FEISHU_TIMEOUT_SECONDS: float = float(os.getenv("FEISHU_TIMEOUT_SECONDS", "8"))

    # 短信验证码（可选）：未配置时对账单自动降级为「口令」方式
    # SMS_PROVIDER 支持 console（写日志，供测试）与 aliyun（阿里云短信）
    SMS_PROVIDER: str = os.getenv("SMS_PROVIDER", "")
    SMS_SIGN_NAME: str = os.getenv("SMS_SIGN_NAME", "")
    SMS_TEMPLATE_CODE: str = os.getenv("SMS_TEMPLATE_CODE", "")
    ALIYUN_ACCESS_KEY_ID: str = os.getenv("ALIYUN_ACCESS_KEY_ID", "")
    ALIYUN_ACCESS_KEY_SECRET: str = os.getenv("ALIYUN_ACCESS_KEY_SECRET", "")
    SMS_CODE_TTL_MINUTES: int = int(os.getenv("SMS_CODE_TTL_MINUTES", "10"))
    SMS_MAX_ATTEMPTS: int = int(os.getenv("SMS_MAX_ATTEMPTS", "5"))

    # 注册/开户专用短信通道：留空则跟随 SMS_PROVIDER；两者都为空时默认 console 演练，
    # 不影响对账单的「口令模式」（对账单仍只在配置 SMS_PROVIDER 时启用短信）
    REGISTER_SMS_PROVIDER: str = os.getenv("REGISTER_SMS_PROVIDER", "")

    # 信用额度管控：off / warn / block，默认只提示不拦截，避免影响既有流程
    CREDIT_POLICY: str = os.getenv("CREDIT_POLICY", "warn").strip().lower()

    # 销售发货模式：
    #   outbound=审批通过只确认订单，库存由「出库单确认发货」扣减（默认，支持分批发货）；
    #   direct  =沿用旧行为，审批通过即扣库存，不要求出库单。
    SALES_SHIPPING_MODE: str = os.getenv("SALES_SHIPPING_MODE", "outbound").strip().lower()

    # 盘点差异是否必须二次审批：1=有差异先挂起，等第二个人复核后调整库存
    STOCKTAKE_APPROVAL: str = os.getenv("STOCKTAKE_APPROVAL", "1").strip()

    # 成本核算方式：moving_average=移动加权平均（默认），fifo=先进先出（按批次成本层结转 COGS）
    COST_METHOD: str = os.getenv("COST_METHOD", "moving_average").strip().lower()

    # 进程内定时调度器：没有它，库存预警只在业务动作发生时触发，没人动库存就永远不预警
    SCHEDULER_ENABLED: bool = os.getenv("SCHEDULER_ENABLED", "1") not in ("0", "false", "False", "")
    SCHEDULER_TICK_SECONDS: int = int(os.getenv("SCHEDULER_TICK_SECONDS", "60"))
    ALERT_SCAN_MINUTES: int = int(os.getenv("ALERT_SCAN_MINUTES", "30"))
    EXPIRY_SCAN_MINUTES: int = int(os.getenv("EXPIRY_SCAN_MINUTES", "60"))
    AUTOMATION_INTERVAL_MINUTES: int = int(os.getenv("AUTOMATION_INTERVAL_MINUTES", "10"))
    # 审批超时巡检周期（分钟）：扫描待审批单据，按超时规则提醒或升级
    APPROVAL_SLA_SCAN_MINUTES: int = int(os.getenv("APPROVAL_SLA_SCAN_MINUTES", "15"))
    # 数据一致性定时全量检测：0 表示关闭（默认关闭，避免小库无谓开销；生产可按需开启）
    CONSISTENCY_SCAN_MINUTES: int = int(os.getenv("CONSISTENCY_SCAN_MINUTES", "0"))

    # ---- AI 自动工作中心：持久化任务引擎 ----
    AUTONOMOUS_ENABLED: bool = os.getenv("AUTONOMOUS_ENABLED", "1") not in ("0", "false", "False", "")
    AUTONOMOUS_TICK_SECONDS: int = int(os.getenv("AUTONOMOUS_TICK_SECONDS", "30"))
    # 任务租约（秒）：超过租约仍未心跳视为执行者失联，任务会被回收重试
    AUTONOMOUS_LEASE_SECONDS: int = int(os.getenv("AUTONOMOUS_LEASE_SECONDS", "180"))
    AUTONOMOUS_MAX_ATTEMPTS: int = int(os.getenv("AUTONOMOUS_MAX_ATTEMPTS", "3"))
    AUTONOMOUS_RETRY_BASE_SECONDS: int = int(os.getenv("AUTONOMOUS_RETRY_BASE_SECONDS", "30"))
    AUTONOMOUS_MAX_TASKS_PER_TICK: int = int(os.getenv("AUTONOMOUS_MAX_TASKS_PER_TICK", "10"))
    AUTONOMOUS_MAX_OUTBOX_PER_TICK: int = int(os.getenv("AUTONOMOUS_MAX_OUTBOX_PER_TICK", "20"))
    # 任务最大执行时长（秒）：超过即判定卡死并回收，0 表示不限制
    AUTONOMOUS_TASK_TIMEOUT_SECONDS: int = int(os.getenv("AUTONOMOUS_TASK_TIMEOUT_SECONDS", "3600"))
    # 指标口径：一条自动完成的任务折算节省的人工操作分钟数
    AUTONOMOUS_SAVED_MINUTES_PER_TASK: int = int(os.getenv("AUTONOMOUS_SAVED_MINUTES_PER_TASK", "6"))

    # ---- 客户订单智能收件箱 ----
    # 客户订单单价与系统售价偏差容忍度（%），超过即标记价格风险
    ORDER_INTAKE_PRICE_TOLERANCE: float = float(os.getenv("ORDER_INTAKE_PRICE_TOLERANCE", "10"))
    # 客户订单文件大小上限（MB）：与文档导入共用同一套上限
    ORDER_INTAKE_MAX_MB: int = int(os.getenv("ORDER_INTAKE_MAX_MB", "20"))
    # L3 动作金额阈值（元）：超过该金额的自动执行必须转审批
    AUTONOMOUS_APPROVAL_AMOUNT: float = float(os.getenv("AUTONOMOUS_APPROVAL_AMOUNT", "50000"))

    # 数据备份：默认开启，由调度器按间隔（小时）自动生成完整备份；显式设 0 可关闭
    BACKUP_AUTO_ENABLED: bool = os.getenv("BACKUP_AUTO_ENABLED", "1") not in ("0", "false", "False", "")
    BACKUP_AUTO_INTERVAL_HOURS: int = int(os.getenv("BACKUP_AUTO_INTERVAL_HOURS", "24"))
    # 异地/第二存储目录：配置后每次备份同步复制 ZIP 与 .sha256 校验文件，避免只有唯一本地副本
    BACKUP_MIRROR_DIR: str = os.getenv("BACKUP_MIRROR_DIR", "")
    # 备份保留数量（主目录与镜像目录同时清理最旧备份，<=0 表示不自动清理）
    BACKUP_RETENTION_COUNT: int = int(os.getenv("BACKUP_RETENTION_COUNT", "30"))
    # 开放 API 限流后端：db（默认，多实例共享数据库原子计数）或 memory（单进程滑动窗口）
    OPEN_API_RATE_LIMIT_BACKEND: str = os.getenv("OPEN_API_RATE_LIMIT_BACKEND", "db").strip().lower()

    @property
    def llm_enabled(self) -> bool:
        return bool(self.LLM_API_KEY)

    @property
    def vision_enabled(self) -> bool:
        return bool(self.VISION_API_KEY)

    @property
    def feishu_enabled(self) -> bool:
        return bool(self.FEISHU_WEBHOOK_URL)

    @property
    def sms_enabled(self) -> bool:
        """配置了提供方才算启用；否则对账单走口令模式。"""
        return bool(self.SMS_PROVIDER)


def _load_or_create_secret_key() -> str:
    """未显式配置 SECRET_KEY 时，在数据目录生成并复用随机密钥。

    禁止用代码内置默认值签发 JWT：默认值是公开的，任何知道它的人都能伪造管理员令牌。
    首次启动生成 48 字节随机密钥并持久化（仅当前系统用户可读写），后续重启复用，
    已登录会话不会因重启失效；显式配置 SECRET_KEY 环境变量时优先使用环境变量。
    """
    import secrets

    key_file = DATA_DIR / ".secret_key"
    try:
        existing = key_file.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    generated = secrets.token_urlsafe(48)
    try:
        fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # 多进程同时首次启动：以先写入者为准，保证所有进程使用同一密钥
        return key_file.read_text(encoding="utf-8").strip()
    except OSError:
        # 数据目录不可写时退回进程内随机密钥，至少不暴露公开默认值
        return generated
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(generated)
    return generated


settings = Settings()

# 安全加固：不再使用公开的默认 SECRET_KEY，未配置时自动生成并持久化到数据目录
if settings.SECRET_KEY == "dev-secret-key-please-change-in-production":
    settings.SECRET_KEY = _load_or_create_secret_key()
    print(
        "\n[安全提示] 未显式配置 SECRET_KEY，已使用数据目录自动生成的随机密钥（.secret_key）。\n"
        "多实例/共享部署请在 .env 中设置统一的随机 SECRET_KEY。"
    )

# 配置写错要在启动时立刻失败，不能悄悄退回某个默认策略
if settings.CREDIT_POLICY not in CREDIT_POLICIES:
    raise ValueError(
        f"CREDIT_POLICY 只能是 {'/'.join(CREDIT_POLICIES)}，当前为「{settings.CREDIT_POLICY}」"
    )

if settings.SALES_SHIPPING_MODE not in ("outbound", "direct"):
    raise ValueError(
        f"SALES_SHIPPING_MODE 只能是 outbound 或 direct，当前为「{settings.SALES_SHIPPING_MODE}」"
    )

if settings.COST_METHOD not in ("moving_average", "fifo"):
    raise ValueError(
        f"COST_METHOD 只能是 moving_average 或 fifo，当前为「{settings.COST_METHOD}」"
    )

_LLM_LIMITS = {
    "LLM_TIMEOUT_SECONDS": (settings.LLM_TIMEOUT_SECONDS, 1.0, 300.0),
    "LLM_MAX_TOOL_ROUNDS": (settings.LLM_MAX_TOOL_ROUNDS, 1, 12),
    "LLM_MAX_TOOL_CALLS": (settings.LLM_MAX_TOOL_CALLS, 1, 60),
    "LLM_TEMPERATURE": (settings.LLM_TEMPERATURE, 0.0, 2.0),
    "LLM_MAX_HISTORY": (settings.LLM_MAX_HISTORY, 0, 40),
    "LLM_TOOL_RESULT_CHARS": (settings.LLM_TOOL_RESULT_CHARS, 500, 60000),
}
for _name, (_value, _low, _high) in _LLM_LIMITS.items():
    if not _low <= _value <= _high:
        raise ValueError(f"{_name} 必须在 {_low}~{_high} 之间，当前为 {_value}")
del _name, _value, _low, _high


def is_postgres_url(url: str | None = None) -> bool:
    value = (url if url is not None else settings.DATABASE_URL) or ""
    return value.startswith("postgresql://") or value.startswith("postgresql+")


def is_sqlite_url(url: str | None = None) -> bool:
    value = (url if url is not None else settings.DATABASE_URL) or ""
    return value.startswith("sqlite")


def validate_database_config() -> None:
    """生产环境强制 PostgreSQL：配置缺失或为 SQLite 时立即失败，禁止静默回退。

    开发/测试/本地演示（APP_ENV 未设为 production）仍可使用 SQLite；
    正式企业环境必须设置 APP_ENV=production 与 postgresql:// 的 DATABASE_URL。
    """
    url = (settings.DATABASE_URL or "").strip()
    if settings.IS_PRODUCTION:
        if not url or is_sqlite_url(url):
            raise RuntimeError(
                "生产环境（APP_ENV=production）必须显式配置 PostgreSQL 的 DATABASE_URL，"
                "例如 postgresql+psycopg2://erp:password@db-host:5432/ai_erp；"
                "系统禁止在生产环境静默回退 SQLite。"
            )
        if not is_postgres_url(url):
            scheme = url.split("://", 1)[0] if "://" in url else url
            raise RuntimeError(
                f"生产环境 DATABASE_URL 必须是 PostgreSQL 连接串，当前不受支持：{scheme}://..."
            )
        try:
            import psycopg2  # noqa: F401
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确修复方式
            raise RuntimeError(
                "生产环境使用 PostgreSQL 需要安装驱动：pip install psycopg2-binary"
            ) from exc
    if is_postgres_url(url):
        if "psycopg2" not in url and "psycopg" not in url and "+" not in url.split("://", 1)[0]:
            # 裸 postgresql:// 由 SQLAlchemy 默认选择 psycopg2 驱动，保持兼容
            pass
