import re
from enum import StrEnum

from bwd.kernel import enums
from bwd.kernel.settings import ROOT


def test_all_enums_match_contract_including_case_and_no_aliases() -> None:
    contract = (ROOT / "contracts/enums.md").read_text().split("## 1.", 1)[1]
    blocks = re.split(r"^- \*\*`(\w+)`\*\*", contract, flags=re.MULTILINE)
    expected = {}
    for name, body in zip(blocks[1::2], blocks[2::2], strict=True):
        first = body.splitlines()[0]
        if name == "KbEdgeType":
            values = re.findall(r"^\| `(\w+)` \|", body, re.MULTILINE)
        elif first.endswith(":"):
            values = re.findall(r"^  - `([^`]+)`", body, re.MULTILINE)
        else:
            values = re.findall(r"`([^`]+)`", first.rsplit(": ", 1)[1])
        assert values, name
        expected[name] = values
    actual = {
        k: [v.value for v in cls.__members__.values()]
        for k, cls in vars(enums).items()
        if isinstance(cls, type) and issubclass(cls, StrEnum) and cls is not StrEnum
    }
    assert actual == expected
    print(f"Enum contract: {len(actual)} types, {sum(map(len, actual.values()))} values")
