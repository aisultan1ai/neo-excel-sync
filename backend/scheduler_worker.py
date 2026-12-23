import logging
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler

from db.migrations import init_all
from services.hrp_monitor import tick as hrp_monitor_tick
from services.trade_monitor.runner import tick as trade_monitor_tick

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s", force=True
)
log = logging.getLogger(__name__)

_HEARTBEAT = Path("/tmp/scheduler_alive")


def _heartbeat():
    _HEARTBEAT.touch()


init_all()

scheduler = BlockingScheduler(timezone="UTC")
scheduler.add_job(_heartbeat, "interval", minutes=1, id="heartbeat")
# Мониторинг сделок: время и режим берутся из настроек раздела (проверяем каждую минуту).
# Проверка может идти дольше минуты — повторные тики в это время просто пропускаются.
scheduler.add_job(trade_monitor_tick, "interval", minutes=1, id="trade_monitor",
                  max_instances=1, coalesce=True, misfire_grace_time=120)
# Маржа Hidden Road: частота опроса и пороги берутся из настроек раздела «Риск и маржа».
scheduler.add_job(hrp_monitor_tick, "interval", minutes=1, id="hrp_monitor",
                  max_instances=1, coalesce=True, misfire_grace_time=60)

_HEARTBEAT.touch()
log.info("Scheduler worker started: trade monitor and margin monitor tick every minute "
         "(автоматические кешауты Funding Fee отключены).")
scheduler.start()
