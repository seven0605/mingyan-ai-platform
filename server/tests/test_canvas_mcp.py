from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from server.canvas_mcp import Bridge, EXTERNAL, handle_rpc


def test_mcp_boundary():
    def lookup(pid):
        return SimpleNamespace(items=[SimpleNamespace(name=pid,kind="scene",description="雨",primaryReferenceImageId=None)])
    # macOS limits local socket addresses to 103 bytes, shorter than pytest's tmp_path.
    tmp = tempfile.TemporaryDirectory(dir="/tmp")
    bridge = Bridge(str, lambda _:None, lookup, lambda _:[], Path(tmp.name)/"test.sock")
    try:
        token=bridge.bind("A","drawing",False)["token"]
        def call(tool,**args):
            return {"jsonrpc":"2.0","method":"tools/call","id":8,"params":{"name":tool,"arguments":args}}
        assert "error" in bridge.browser("mcp",token,call("mingyan_assets",pid="B"))
        assert '"name": "A"' in bridge.browser("mcp",token,call("mingyan_assets"))["result"]["content"][0]["text"]
        assert "error" in handle_rpc(call("canvas_apply_ops",ops=[]),EXTERNAL,bridge.invoke)
        result=[]
        worker=threading.Thread(target=lambda:result.append(bridge.invoke("canvas_get_state",{})))
        worker.start()
        job=bridge.browser("poll",token,{})
        assert job["canvasId"]=="drawing"
        bridge.browser("result",token,{"id":job["id"],"result":{"nodeCount":1}})
        worker.join(timeout=2)
        binding=result[0]["binding"]
        write=call("canvas_create_text_nodes",binding=binding,items=[{"text":"test"}])
        assert handle_rpc(write,EXTERNAL,bridge.invoke)["result"]["isError"]
        new_token=bridge.bind("B","second",True)["token"]
        with pytest.raises(HTTPException):
            bridge.browser("mcp",token,call("mingyan_assets"))
        assert handle_rpc(write,EXTERNAL,bridge.invoke)["result"]["isError"]
        bridge.browser("disconnect",new_token,{})
        assert handle_rpc(call("canvas_get_state"),EXTERNAL,bridge.invoke)["result"]["isError"]
    finally:
        bridge.close()
        tmp.cleanup()
