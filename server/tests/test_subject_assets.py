from server.app import visible_subject_names


def visible(*subjects):
    return visible_subject_names(list(subjects),
        {"冷霜","暗影卫","护卫","大将军府护卫","侍女"}, {"皇族暗影卫令牌","护卫府邸"})


def test_wardrobe_and_token_are_not_background_extras():
    assert visible("冷霜（玄色暗影卫劲装、束发利落）") == {"冷霜"}
    assert visible("冷霜：袖内携皇族暗影卫令牌", "大将军府护卫：两名，深灰护卫服，戴铁额冠",
                   "皇族暗影卫令牌：暗金玄铁") == {"冷霜","大将军府护卫"}
    assert visible("皇族暗影卫令牌","护卫府邸") == set()


def test_explicit_actors_and_action_subjects_remain_visible():
    assert visible("冷霜（玄色暗影卫劲装）","暗影卫","护卫") == {"冷霜","暗影卫","护卫"}
    assert visible("冷霜（侍女与护卫服从命令）") == {"冷霜","侍女","护卫"}
    assert visible("护卫拿起皇族暗影卫令牌","大将军府护卫") == {"大将军府护卫","护卫"}
