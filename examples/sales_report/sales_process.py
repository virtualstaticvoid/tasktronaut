import csv
import json
import logging
import random
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import tasktronaut as ttn
from tasktronaut.utils import to_kwargs

logger = logging.getLogger(__name__)

REGIONS = ("north", "south", "east", "west")


class TimedTasks(ttn.ProcessDefinition):  # pylint: disable=abstract-method
    """Base class which logs how long each task takes, and gives each one a logger."""

    @contextmanager
    def around_task(self, identifier, step, description, context):
        # attributes set on the context are available to the task
        context.logger = logger.getChild(step)
        started = time.perf_counter()
        with super().around_task(identifier, step, description, context):
            yield
        # not reached if the task fails
        logger.info("%s took %.3fs", description or step, time.perf_counter() - started)


class RegionProcess(TimedTasks):
    """Downloads and summarises the sales of one region. Used as a sub-process."""

    def define_process(self, builder: ttn.Builder):
        # replaces the `directory` argument with the paths which the tasks need
        with builder.transform(self.region_files) as region:
            region.task(self.download)
            region.task(self.summarise)

    def region_files(self, directory: str, region: str, **_) -> Dict[str, Any]:
        return {
            "region": region,
            "sales_file": f"{directory}/{region}.csv",
            "summary_file": f"{directory}/{region}.json",
        }

    # retried immediately; with a `retry_interval`, a worker must run the scheduler
    @ttn.task(timeout="1m", retries=2)
    def download(self, region: str, sales_file: str, context: ttn.Context, **_):
        if region not in REGIONS:
            # trying again won't help
            raise ttn.NonRetryableProcessError(f"Unknown region: {region}")

        # simulate a service which is unavailable the first time it is used
        attempted = Path(f"{sales_file}.attempted")
        if region == "north" and not attempted.exists():
            attempted.touch()
            raise ConnectionError("Sales service is unavailable")

        rng = random.Random(region)
        with open(sales_file, "w", encoding="UTF-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["order", "amount"])
            writer.writerows([n, rng.randint(10, 500)] for n in range(100))
        context.logger.info("Downloaded sales of %s", region)

    def summarise(self, region: str, sales_file: str, summary_file: str, **_):
        with open(sales_file, encoding="UTF-8", newline="") as f:
            amounts = [int(row["amount"]) for row in csv.DictReader(f)]

        summary = {"region": region, "orders": len(amounts), "total": sum(amounts)}
        Path(summary_file).write_text(json.dumps(summary), encoding="UTF-8")


class SalesReportProcess(TimedTasks):
    """
    Creates a report from the sales of several regions.

    Tasks can run in different worker processes, so they share their results as files,
    within a directory which all of the workers can access.
    """

    description = "Create sales report"

    def define_process(self, builder: ttn.Builder):
        builder.expected_arguments(directory=str, regions=List[str])

        builder.task(self.check_regions, description="Check regions")

        # regions are processed at the same time, with the steps of each one in order
        with builder.concurrent() as block:
            for region in block.each(self.each_region):
                region.sub_process(RegionProcess)

        # waits for every region
        builder.task(self.write_report, description="Write report")

        if builder.option("show", False):
            builder.task(self.show_report, description="Show report")

    def each_region(
        self, regions: List[str], **kwargs
    ) -> Iterator[Tuple[Dict[str, Any], str]]:
        for region in regions:
            yield to_kwargs(kwargs, region=region), f"Process {region} region"

    def check_regions(self, regions: List[str], **_):
        if not regions:
            raise ttn.CancelProcessError("There are no regions to report")

    def write_report(self, directory: str, regions: List[str], **_):
        summaries = [
            json.loads(Path(directory, f"{region}.json").read_text(encoding="UTF-8"))
            for region in regions
        ]
        lines = [
            f"{s['region']:<10}{s['orders']:>8}{s['total']:>10}" for s in summaries
        ]
        total = sum(s["total"] for s in summaries)
        orders = sum(s["orders"] for s in summaries)
        lines.append(f"{'total':<10}{orders:>8}{total:>10}")
        Path(directory, "report.txt").write_text(
            "\n".join(lines) + "\n", encoding="UTF-8"
        )

    def show_report(self, directory: str, **_):
        report = Path(directory, "report.txt").read_text(encoding="UTF-8")
        logger.info("Sales report:\n%s", report)

    def on_completed(self, identifier: str):
        logger.info("Report %s is ready", identifier)

    def on_failed(self, identifier: str, step: str, e: Exception):
        # also called when a region fails, and for attempts which will be retried
        logger.warning("Report %s failed to %s: %s", identifier, step, e)

    def on_cancelled(self, identifier: str):
        logger.info("Report %s isn't needed", identifier)
