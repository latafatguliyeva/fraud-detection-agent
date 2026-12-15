"""Job 5 · Rule 5's pairs. Map: key each row by (hour, amount). Reduce: if the group holds both a TRANSFER and a
CASH_OUT, append 1 to every row in it, otherwise 0."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol


class PairsJob(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawValueProtocol

    def mapper(self, _, line):
        p = line.split(",", 3)
        yield f"{p[0]}|{p[2]}", line                      # step | amount

    def reducer(self, key, rows):
        rows = list(rows)
        kinds = {row.split(",", 2)[1] for row in rows}
        pair = 1 if "TRANSFER" in kinds and "CASH_OUT" in kinds else 0
        for row in rows:
            yield None, f"{row},{pair}"


if __name__ == "__main__":
    PairsJob.run()
