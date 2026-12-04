import json

from bwd.apps.api.main import app
from bwd.kernel.settings import ROOT

target = ROOT / "contracts/api/openapi.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n")
print(target.relative_to(ROOT))
