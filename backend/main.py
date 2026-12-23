import logging
import os

import bcrypt
import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from core.config import CORS_ORIGINS
from core.limiter import limiter
from db.migrations import init_all
from db import users as users_db
from excel_reconcile_single import register_excel_reconcile
from services import trade_export as trade_export_service
from utils.cache import cleanup_cache, cleanup_unity_exchange_cache

from routers import (
    auth,
    users,
    departments,
    settings,
    sverka,
    splits,
    tasks,
    positions,
    unity_exchange,
    funding_fee,
    cashout,
    convert_template,
    investor_reports,
    income,
    crypto_tx,
    trade_monitor,
    hrp,
    trade_export,
)
from routers import balance_history

pd.set_option("future.no_silent_downcasting", True)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s", force=True
)
log = logging.getLogger(__name__)

_debug = os.getenv("ENABLE_DOCS", "false").lower() in ("1", "true", "yes")
app = FastAPI(
    title="NeoExcelSync API",
    docs_url="/docs" if _debug else None,
    redoc_url="/redoc" if _debug else None,
    openapi_url="/openapi.json" if _debug else None,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

register_excel_reconcile(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in CORS_ORIGINS if o.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(departments.router)
app.include_router(settings.router)
app.include_router(sverka.router)
app.include_router(splits.router)
app.include_router(tasks.router)
app.include_router(positions.router)
app.include_router(unity_exchange.router)
app.include_router(funding_fee.router)
app.include_router(cashout.router)
app.include_router(balance_history.router)
app.include_router(convert_template.router)
app.include_router(investor_reports.router)
app.include_router(income.router)
app.include_router(crypto_tx.router)
app.include_router(trade_monitor.router)
app.include_router(hrp.router)
app.include_router(trade_export.router)

_scheduler = BackgroundScheduler(timezone="UTC")


@app.on_event("startup")
def startup_event():
    init_all()
    _scheduler.add_job(cleanup_cache, "interval", minutes=15, id="cache_cleanup")
    _scheduler.add_job(cleanup_unity_exchange_cache, "interval", minutes=15, id="unity_cache_cleanup")
    _scheduler.start()
    log.info("Database initialized.")
    try:
        trade_export_service.recover()
    except Exception as e:
        log.error("trade export recover: %s", e, exc_info=True)

    try:
        init_user = os.getenv("INIT_ADMIN_USERNAME")
        init_pass = os.getenv("INIT_ADMIN_PASSWORD")
        init_dept = os.getenv("INIT_ADMIN_DEPARTMENT", "Admin")
        init_is_admin = os.getenv("INIT_ADMIN_IS_ADMIN", "true").lower() in ("1", "true", "yes", "y")

        if init_user and init_pass:
            if users_db.count_users() == 0:
                salt = bcrypt.gensalt()
                hashed = bcrypt.hashpw(init_pass.encode("utf-8"), salt).decode("utf-8")
                ok = users_db.create_new_user(init_user, hashed, init_dept, init_is_admin)
                if ok:
                    log.info("Bootstrap admin '%s' created (dept=%s, admin=%s).", init_user, init_dept, init_is_admin)
                else:
                    log.critical("Bootstrap admin creation FAILED — create_new_user returned False. Check DB logs.")
            else:
                log.info("Bootstrap admin skipped (users already exist).")
    except Exception:
        log.critical(
            "Bootstrap admin creation FAILED — server is starting without a guaranteed admin account. "
            "Check DB connectivity and INIT_ADMIN_* env vars.",
            exc_info=True,
        )
