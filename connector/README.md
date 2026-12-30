# nestyx-gate-connect

Connects MCP clients that can only start a local program to a
[Nestyx Gate](https://github.com/darcano1/nestyx-gate). One file, Python 3.9+,
no dependencies.

```bash
export NESTYX_GATE_TOKEN=...   # agent token from the dashboard
nestyx-gate-connect --url https://gate.example.com:8444/mcp --ca-file nestyx-gate-ca.crt
```

The token is read from the environment only, because command-line arguments are
visible to other users of the machine.
