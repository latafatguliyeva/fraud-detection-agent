"""Job 1 · Clean. Map: parse and drop bad rows (counted). Reduce: keep one copy of each exact duplicate."""
import os
import sys

sys.path.insert(0, os.environ.get("PAYSIM_LIB") or os.path.join(os.path.dirname(__file__), "..", "..", "lib", "python"))
from mrjob.job import MRJob
from mrjob.protocol import RawProtocol, RawValueProtocol

from paysim_analyst.mr_rows import parse_raw


class CleanJob(MRJob):
    INPUT_PROTOCOL = RawValueProtocol
    INTERNAL_PROTOCOL = RawProtocol
    OUTPUT_PROTOCOL = RawValueProtocol

    def mapper(self, _, line):
        if line.startswith("step,"):                      # the CSV header
            return
        self.increment_counter("clean", "raw")
        reason, key, row = parse_raw(line)
        if reason:
            self.increment_counter("clean", reason)
            return
        yield key, row

    def reducer(self, key, rows):
        rows = list(rows)
        if len(rows) > 1:
            self.increment_counter("clean", "duplicates", len(rows) - 1)
        yield None, rows[0]


if __name__ == "__main__":
    CleanJob.run()
