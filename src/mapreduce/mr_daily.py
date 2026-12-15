"""Job 4 · Rule 3's count. Map: key each row by (receiver, day). Reduce: count the TRANSFERs in the group and
append that count to every row in it (0 for merchant receivers)."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol


class DailyJob(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawValueProtocol

    def mapper(self, _, line):
        p = line.split(",")
        yield f"{p[6]}|{p[8]}", line                      # nameDest | day

    def reducer(self, key, rows):
        rows = list(rows)
        n = sum(1 for row in rows if row.split(",", 2)[1] == "TRANSFER") if key.startswith("C") else 0
        for row in rows:
            yield None, f"{row},{n}"


if __name__ == "__main__":
    DailyJob.run()
