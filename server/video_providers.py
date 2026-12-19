"""Backend-only video protocol selection. No endpoint or adapter is accepted from the canvas."""
from server import happywan

# Compatibility for the models shipped before the catalog had reference policies.
DEFAULTS = {
    "https://shuikule.top/v1": happywan.ReferencePolicy(delivery="temporary",format="workbench"),
    "https://shuikule.top": happywan.ReferencePolicy(delivery="temporary",format="workbench"),
}


def policy(root,base):
    key=base.rstrip("/")
    configured=happywan.catalog(root).referencePolicies
    return configured.get(key) or DEFAULTS.get(key) or happywan.ReferencePolicy()


def automatic(root,base):
    return policy(root,base).delivery == "temporary"


def check(policy,videos,audios):
    if policy.format == "images" and (videos or audios):
        raise ValueError("当前视频服务只接收参考图，不能省略已连接的视频或音频。")


def fields(policy,ratio,images,videos,audios):
    """Serialize the already ordered slots without changing prompt indices."""
    check(policy,videos,audios)
    if policy.format == "images":
        return {"images":list(images)}
    if policy.format == "workbench":
        return {"metadata":{
            "__workbench_passthrough":{"aspect_ratio":ratio,"resolution":"720p"},
            "__workbench_refs":{"reference_image_urls":list(images),
                                "reference_video_urls":list(videos),
                                "reference_audio_urls":list(audios)}}}
    raise ValueError("无法识别视频服务的素材格式。")
