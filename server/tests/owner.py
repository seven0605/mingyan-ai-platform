"""Explicitly authorize only operator requests made by existing integration fixtures."""


def owner_headers(client):
    return {"X-Mingyan-Operator": client.app.state.operator.issue()}
