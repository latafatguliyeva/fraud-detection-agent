"""Job 2 · Rule 1's limit. Map: (type, amount) for training-day rows. Reduce: exact 99th percentile with linear
interpolation, the same definition as Spark's percentile()."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol

from paysim_analyst.mr_rows import split
from paysim_analyst.rules import PERCENTILE


class P99Job(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawProtocol

    def mapper(self, _, line):
        r = split(line)
        if not r["test"]:
            yield r["type"], r["amount_key"]

    def reducer(self, kind, amounts):
        values = sorted(float(a) for a in amounts)
        pos = PERCENTILE * (len(values) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(values) - 1)
        yield kind, repr(values[lo] + (values[hi] - values[lo]) * (pos - lo))


if __name__ == "__main__":
    P99Job.run()
