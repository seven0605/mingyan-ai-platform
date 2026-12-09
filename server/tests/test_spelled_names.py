from server.character_catalog import evidence_issues, source_name_spellings


def test_explicitly_spelled_name_keeps_canonical_identity_and_literal_quotes():
    source='他想起师兄，在心里念着这三个字：玄、丹、宁！'
    quote='在心里念着这三个字：玄、丹、宁！'
    finding=dict(name='玄丹宁', aliases=['师兄'], evidence=[quote])
    assert evidence_issues([finding], source)==[]
    asset=dict(kind='character',name='玄丹宁',state='未出场，外观待确认',evidence=[quote])
    assert evidence_issues([asset],source,'assets')==[]
    assert finding['name']=='玄丹宁' and finding['evidence']==[quote]
    assert asset['name']=='玄丹宁' and asset['evidence']==[quote]


def test_lists_and_partial_words_do_not_create_names():
    for source in ['药柜有玄、丹、宁三味药。','这三个字：玄、丹、宁静。','他看到玄、丹、宁。']:
        assert source_name_spellings('玄丹宁',source)==[]
        assert evidence_issues([dict(name='玄丹宁',aliases=[],evidence=[source])],source)


def test_spelled_name_does_not_allow_rewritten_quotes():
    source='他的姓名是：玄、丹、宁！'
    row=dict(name='玄丹宁',aliases=[],evidence=['他的姓名是：玄丹宁！'])
    assert any(i['field']=='evidence.0' for i in evidence_issues([row],source))


def test_spaced_spelling_restores_actual_source_quote():
    source='他说出这个名字：玄 、 丹 、 宁！'
    row=dict(name='玄丹宁',aliases=[],evidence=['他说出这个名字：玄、丹、宁！'])
    assert evidence_issues([row],source)==[]
    assert row['evidence']==[source]
