import argparse
import tempfile

import redis

from sales_process import REGIONS, SalesReportProcess
from tasktronaut.backends.rq import RqBackend, RqQueue


def main():
    parser = argparse.ArgumentParser(description="Enqueue a sales report.")
    parser.add_argument("regions", nargs="*", help="regions to report")
    parser.add_argument("--none", action="store_true", help="report no regions")
    parser.add_argument("--show", action="store_true", help="log the report")
    args = parser.parse_args()

    queue = RqQueue(connection=redis.Redis())
    # applies to tasks which don't have their own timeout
    backend = RqBackend(queue=queue, timeout="5m")

    directory = tempfile.mkdtemp(prefix="sales-report-")
    process = SalesReportProcess.build(
        directory=directory,
        regions=[] if args.none else args.regions or list(REGIONS),
        options={"show": args.show},
    )
    process.enqueue(backend=backend)

    print(f"Process {process.identifier} enqueued.")
    print(f"The report will be written to {directory}/report.txt")


if __name__ == "__main__":
    main()
