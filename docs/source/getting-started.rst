Getting Started with Tasktronaut
=================================

Welcome to Tasktronaut!

This guide will help you install the library, set up your first process, and run it successfully.

Installation
------------

Prerequisites
~~~~~~~~~~~~~

Tasktronaut requires:

- Python 3.10 or higher
- pip (Python package manager)
- A `Redis <https://redis.io>`_ server, to run processes with the RQ backend

Installing from PyPI
~~~~~~~~~~~~~~~~~~~~

The easiest way to install Tasktronaut is using pip:

.. code-block:: bash

    pip install "tasktronaut[rq]"

For a specific version:

.. code-block:: bash

    pip install "tasktronaut[rq]==0.5.0"

The ``rq`` extra installs `RQ <https://python-rq.org>`_, which the
:class:`~tasktronaut.backends.rq.RqBackend` uses to execute processes. Leave it out if you
only use your own backend.

Installing from Source
~~~~~~~~~~~~~~~~~~~~~~

To install the development version from the repository:

.. code-block:: bash

    git clone https://github.com/virtualstaticvoid/tasktronaut.git
    cd tasktronaut
    uv sync

Verifying Your Installation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Verify the installation was successful by importing Tasktronaut in a Python shell:

.. code-block:: python

    >>> import tasktronaut
    >>> print(tasktronaut.__version__)
    x.x.x

If you see the version number without errors, you're ready to go!

Configuring RQ Workers
~~~~~~~~~~~~~~~~~~~~~~

When executing processes with RQ, use :class:`tasktronaut.backends.rq.RqQueue` as the
queue class of your workers, so that each step of a process is enqueued as soon as the
steps it depends on have finished, even when many workers are busy:

.. code-block:: bash

    rq worker --queue-class tasktronaut.backends.rq.RqQueue

With ``django-rq``, mix :class:`tasktronaut.backends.rq.JobScopedReadyJobRegistryMixin`
into the queue class and configure it with the ``QUEUE_CLASS`` setting:

.. code-block:: python

    from django_rq.queues import DjangoRQ
    from tasktronaut.backends.rq import JobScopedReadyJobRegistryMixin

    class ApplicationQueue(JobScopedReadyJobRegistryMixin, DjangoRQ):
        pass

    # settings.py
    RQ = {"QUEUE_CLASS": "myapp.queues.ApplicationQueue"}

See :ref:`django-transactions` before enqueueing processes within a database transaction.


Your First Process
------------------

Creating a Simple Process
~~~~~~~~~~~~~~~~~~~~~~~~~~

Let's create a basic process with three sequential tasks. Create a file called ``greeting_process.py``:

.. code-block:: python

    from tasktronaut import ProcessDefinition, Builder

    class GreetingProcess(ProcessDefinition):
        """A simple process that greets the user."""

        def define_process(self, builder: Builder):
            builder.task(self.say_hello)
            builder.task(self.say_name)
            builder.task(self.say_goodbye)

        def say_hello(self, **kwargs):
            print("Hello!")

        def say_name(self, name: str = "World", **kwargs):
            print(f"Nice to meet you, {name}.")

        def say_goodbye(self, **kwargs):
            print("Goodbye!")

Every task receives all of the arguments of the process, so tasks accept ``**kwargs`` for the
ones they don't use.

Enqueueing the Process
~~~~~~~~~~~~~~~~~~~~~~

Build the process with its arguments, and enqueue it with a backend. Create a file called
``main.py`` in the same directory:

.. code-block:: python

    import redis

    from greeting_process import GreetingProcess
    from tasktronaut.backends.rq import RqBackend, RqQueue

    queue = RqQueue(connection=redis.Redis())
    backend = RqBackend(queue=queue)

    process = GreetingProcess.build(name="Alice")
    process.enqueue(backend)

Define processes in a module which can be imported, rather than in the script you run, since
workers import them by name.

Running the Process
~~~~~~~~~~~~~~~~~~~

With Redis running, enqueue the process, and then start a worker from the same directory:

.. code-block:: bash

    python main.py
    rq worker --burst --queue-class tasktronaut.backends.rq.RqQueue

The output of the worker includes the greeting:

.. code-block:: text

    Hello!
    Nice to meet you, Alice.
    Goodbye!

The ``--burst`` option stops the worker once there is nothing left to run. Leave it out to keep
the worker waiting for more processes.
