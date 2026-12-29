# tasktronaut

[![PyPI version](https://badge.fury.io/py/tasktronaut.svg)](https://badge.fury.io/py/tasktronaut)
[![Codacy Badge](https://app.codacy.com/project/badge/Grade/bdde658b07654efcab8920ec6b8df595)](https://app.codacy.com/gh/virtualstaticvoid/tasktronaut/dashboard)
[![Test](https://github.com/virtualstaticvoid/tasktronaut/actions/workflows/test.yml/badge.svg)](https://github.com/virtualstaticvoid/tasktronaut/actions/workflows/test.yml)

A lightweight task orchestration library for building and running complex workflows in Python.

Define workflows using a simple expressive DSL, with minimal boilerplate. Once defined, processes
can be queued and executed with support for both sequential and concurrent DAG based execution.

## Installation

```bash
pip install "tasktronaut[rq]"
```

Requires Python 3.10 or higher, and Redis to run processes with the [RQ](https://python-rq.org) backend.

## Example

```python
# greeting_process.py
from tasktronaut import Builder, ProcessDefinition


class GreetingProcess(ProcessDefinition):
    def define_process(self, builder: Builder):
        builder.task(self.say_hello)
        with builder.concurrent() as block:
            block.task(self.say_name)
            block.task(self.say_welcome)

    def say_hello(self, **kwargs):
        print("Hello!")

    def say_name(self, name: str, **kwargs):
        print(f"Nice to meet you, {name}.")

    def say_welcome(self, **kwargs):
        print("Welcome!")
```

```python
# main.py
import redis

from greeting_process import GreetingProcess
from tasktronaut.backends.rq import RqBackend, RqQueue

backend = RqBackend(queue=RqQueue(connection=redis.Redis()))
GreetingProcess.build(name="Alice").enqueue(backend)
```

```bash
python main.py
rq worker --queue-class tasktronaut.backends.rq.RqQueue
```

See the [documentation][documentation] for more information.

## License

MIT Copyright (c) 2025 Chris Stefano


<!-- links -->

[documentation]: https://www.virtualstaticvoid.com/tasktronaut/
