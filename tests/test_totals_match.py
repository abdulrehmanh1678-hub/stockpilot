"""The sell screen shows a total before the server works it out. They must never disagree,
because the server refuses a basket whose total isn't the one the customer was told."""

import json
import random
import shutil
import subprocess
from decimal import Decimal

import pytest
from django.conf import settings

from sales.services import work_out

SCRIPT = """
const { workOutTotals } = require(process.argv[1]);
const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(cases.map((c) => workOutTotals(c.amounts, c.discount, c.rate, c.included))));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_browser_and_server_agree():
    rng = random.Random(3)
    cases = [
        {
            "amounts": [rng.choice([rng.randrange(1, 100), rng.randrange(1, 10**7)]) for _ in range(rng.randint(1, 6))],
            "discount": rng.choice([0, 0, 5, 10, 12.5, 33.33, 100, rng.randrange(0, 10001) / 100]),
            "rate": rng.choice([0, 5, 7.25, 8, 17, 19.6, 20, rng.randrange(0, 10001) / 100]),
            "included": rng.random() < 0.5,
        }
        for _ in range(20_000)
    ]
    output = subprocess.run(
        ["node", "-e", SCRIPT, str(settings.BASE_DIR / "static/js/totals.js")],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for case, browser in zip(cases, json.loads(output), strict=True):
        server = work_out(
            [Decimal(amount) / 100 for amount in case["amounts"]],
            discount_percent=Decimal(str(case["discount"])),
            tax_rate=Decimal(str(case["rate"])),
            tax_included=case["included"],
        )
        expected = {name: int(getattr(server, name) * 100) for name in ("subtotal", "tax", "total")}
        assert browser == expected, case
