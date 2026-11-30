import logging
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler

from db.migrations import init_all
from services.trade_monitor.runner import tick as trade_monitor_tick
from utils.scheduler import run_scheduled_cashouts

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s", force=True
)
log = logging.getLogger(__name__)

_HEARTBEAT = Path("/tmp/scheduler_alive")


def _heartbeat():
    _HEARTBEAT.touch()


init_all()

scheduler = BlockingScheduler(timezone="UTC")
scheduler.add_job(run_scheduled_cashouts, "cron", hour=9, minute=0, id="cashout_daily")
scheduler.add_job(_heartbeat, "interval", minutes=1, id="heartbeat")
# Мониторинг сделок: время и режим берутся из настроек раздела (проверяем каждую минуту).
# Проверка может идти дольше минуты — повторные тики в это время просто пропускаются.
scheduler.add_job(trade_monitor_tick, "interval", minutes=1, id="trade_monitor",
                  max_instances=1, coalesce=True, misfire_grace_time=120)

_HEARTBEAT.touch()
log.info("Scheduler worker started: cashouts daily at 09:00 UTC, trade monitor tick every minute.")
scheduler.start()
