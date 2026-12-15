"""Job 3 · Rule 2's count. Map: key each row by (receiver, hour). Reduce: count the group and append the count
to every row in it (0 for merchant receivers, which Rule 2 skips)."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol


class BurstJob(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawValueProtocol

    def mapper(self, _, line):
        p = line.split(",", 7)
        yield f"{p[6]}|{p[0]}", line                      # nameDest | step

    def reducer(self, key, rows):
        rows = list(rows)
        n = len(rows) if key.startswith("C") else 0
        for row in rows:
            yield None, f"{row},{n}"


if __name__ == "__main__":
    BurstJob.run()
