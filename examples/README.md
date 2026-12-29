## Example Applications

The examples need Redis to be running on `localhost:6379`, such as with `task redis-service`.
Run them from their own directory: `./example` enqueues a process, and `./worker --burst` runs it.

### [Greeting](greeting)

A minimal process, with three tasks which run one after another.

### [Sales report](sales_report)

Downloads the sales of several regions at the same time, and combines them into a report. It shows:

* concurrent blocks, `each`, `transform` and sub-processes
* expected arguments, and options which add a step
* timeouts and retries: the first download of the `north` region always fails, and is then retried
* lifecycle hooks, and passing a logger to tasks with the `Context`
* cancelling a process, and failing without a retry

```bash
cd sales_report
./example --show             # every region, and log the report
./example south east         # only some regions
./example --none             # nothing to report, so the process is cancelled
./example south atlantis     # an unknown region, which fails without being retried
./worker --burst
```

Start more than one worker, without `--burst`, for regions to be processed at the same time.
