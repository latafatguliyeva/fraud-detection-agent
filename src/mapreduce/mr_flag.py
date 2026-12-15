"""Job 6 · Flag and score. Map: apply Rules 1-5 and the fraud engine to each row, using Job 2's limits as side
data; emit counts per rule combination and per engine route, split into training and test days.
Combine/Reduce: add the counts up."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol

from paysim_analyst.mr_rows import split
from paysim_analyst.rules import BURST_MIN, DRAIN_LEFT_MAX, DRAIN_TYPES, OUT_TYPES, TRANSFER_DAY_MIN


class FlagJob(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawProtocol

    def configure_args(self):
        super().configure_args()
        self.add_file_arg("--p99", help="Job 2's output: type<TAB>99th percentile")

    def mapper_init(self):
        self.p99 = {}
        with open(self.options.p99, encoding="utf-8") as handle:
            for line in handle:
                kind, value = line.rstrip("\n").split("\t")
                self.p99[kind] = float(value)

    def mapper(self, _, line):
        r = split(line)
        kind, amount, old = r["type"], r["amount"], r["oldbalanceOrg"]
        large = kind in self.p99 and amount > self.p99[kind]
        burst = r["n_in_hour"] >= BURST_MIN
        frequent = kind == "TRANSFER" and r["transfers_in_day"] >= TRANSFER_DAY_MIN
        drain = (kind in DRAIN_TYPES and old is not None and old > 0
                 and -0.01 <= old - amount <= DRAIN_LEFT_MAX * old)
        passes = kind in OUT_TYPES and r["has_pair"] == 1
        route = ("cleared_type" if kind not in OUT_TYPES else "alert_drain" if drain
                 else "alert_pass" if passes else "cleared_checks")
        test = int(r["test"])
        value = f"1,{r['isFraud']}"
        yield "mix|" + "|".join(str(int(v)) for v in (test, large, burst, frequent, drain, passes)), value
        yield f"route|{test}|{route}", value

    def combiner(self, key, values):
        yield key, self._add(values)

    def reducer(self, key, values):
        yield key, self._add(values)

    @staticmethod
    def _add(values):
        rows = fraud = 0
        for v in values:
            a, b = v.split(",")
            rows, fraud = rows + int(a), fraud + int(b)
        return f"{rows},{fraud}"


if __name__ == "__main__":
    FlagJob.run()
