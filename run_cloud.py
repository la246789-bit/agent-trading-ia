"""Un passage des agents (lancé automatiquement par GitHub toutes les ~20 minutes)."""
import os
import sys
import traceback
from pathlib import Path

from app import config, dashboard, db, notify, webdata
from app.engine import Engine


def main():
    action = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ACTION", "auto")) or "auto"
    eng = Engine()
    try:
        eng.run_once(action)
    except Exception as e:
        db.log("Moteur", f"Erreur : {e}\n{traceback.format_exc()[-800:]}", "error")
        eng.notify("Agent trading : erreur", str(e)[:200], 4)
    try:
        if not eng.last_pf:
            eng.portfolio()
        dashboard.build(eng, config.DATA)
        webdata.write(eng, Path(os.environ.get("TA_PAGE", "page_out")))
    except Exception as e:
        print(f"Tableau de bord non mis à jour : {e}\n{traceback.format_exc()}")
    for title, msg, prio in eng.events:
        notify.send(title, msg, prio)
    db.prune()


if __name__ == "__main__":
    main()
