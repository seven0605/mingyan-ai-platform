from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from server import happywan


def test_external_director_segments_stay_separate_and_use_verbatim_copy():
    a,b,c = [SimpleNamespace(episodeNumber=1,groupIndex=n,aspectRatio="16:9",sceneIndex=1,
                              durationSeconds=8,authored=n==2) for n in (1,2,3)]
    profile=SimpleNamespace(maxSeconds=45,minSeconds=4,maxImages=12)
    assert happywan.pack([a,b,c],profile) == [[a],[b],[c]]
    prompt="镜头二\n@图片1 角色\n@图片2 外景\n原句只出现一次。"
    groups={(1,2):dict(videoPrompt=prompt,authoredAssetIds=["first","second"])}
    refs=[dict(assetId="first"),dict(assetId="second")]
    assert happywan.compile_prompt([b],groups,refs,profile) == prompt
    for wrong in [refs[::-1],refs[:1],[]]:
        with pytest.raises(HTTPException):
            happywan.compile_prompt([b],groups,wrong,profile)
    with pytest.raises(HTTPException):
        happywan.compile_prompt([a,b],groups,refs,profile)
