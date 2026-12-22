# Test cases for .semgrep/banking.yml. Never imported; it only has to parse.
import os
import pickle
import subprocess

import yaml

# ruleid: provider-sdk-outside-llm-layer
import openai

# ruleid: provider-sdk-outside-llm-layer
from anthropic import Anthropic


def queries(db, text, name, timeout):
    # ruleid: sql-built-from-strings
    db.execute(text(f"SELECT * FROM cases WHERE reference = '{name}'"))
    # ruleid: sql-built-from-strings
    db.execute(text("SELECT * FROM cases WHERE reference = " + name))
    # ok: sql-built-from-strings
    db.execute(text("SELECT * FROM cases WHERE reference = :name"), {"name": name})
    # ok: sql-built-from-strings
    db.execute(text(f"SET LOCAL statement_timeout = {int(timeout)}"))


def tools(tool, ctx, args, executor, action):
    # ruleid: write-tool-executed-directly
    tool.handler(ctx, args)
    # ruleid: write-tool-executed-directly
    executor.execute_approved(action, None, None)
    # ok: write-tool-executed-directly
    executor.execute("crm.get_customer", args, None)


def routes(app, payments, health, signed_in):
    # ruleid: route-module-without-auth
    app.include_router(payments.router)
    # ok: route-module-without-auth
    app.include_router(payments.router, dependencies=signed_in)
    # ok: route-module-without-auth
    app.include_router(health.router)


def dangerous(value, httpx):
    # ruleid: dangerous-python-call
    eval(value)
    # ruleid: dangerous-python-call
    os.system(value)
    # ruleid: dangerous-python-call
    subprocess.run(value, shell=True)
    # ruleid: dangerous-python-call
    pickle.loads(value)
    # ruleid: dangerous-python-call
    yaml.load(value)
    # ok: dangerous-python-call
    yaml.safe_load(value)
    # ruleid: tls-verification-disabled
    httpx.get("https://example.com", verify=False)
