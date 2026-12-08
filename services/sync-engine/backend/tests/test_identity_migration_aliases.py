import pytest
from app.pipeline.mapping_ir import ObjectRecord,RelationRecord,RowOutput
from app.pipeline.identity_aliases import apply_aliases


def test_alias_preserves_sink_objects_and_both_endpoints():
    plan={'ontology':{'identity_alias_jobs':[9],'classes':[{'entity_key':'A','attributes':[{'field_name':'uid','generation_rule_ref':'identity_rule'}]}]}}
    out=RowOutput(objects=[ObjectRecord('A','new-a',{'uid':'new-a','business':'new-a'},1,'a',0)],relations=[RelationRecord('r','r','A','B','new-a','new-b',1,'a',0)])
    def lookup(pairs):return {'jobs':[9],'ids':[{'new-a':'old-a','new-b':'old-b'}[s] for _,s in pairs]}
    result=apply_aliases(plan,[(0,out)],lookup)[0][1]
    assert result.objects[0].object_id=='old-a'
    assert result.objects[0].values=={'uid':'old-a','business':'new-a'}
    assert (result.relations[0].from_id,result.relations[0].to_id)==('old-a','old-b')
    assert out.objects[0].object_id=='new-a'
    with pytest.raises(ValueError):apply_aliases(plan,[(0,out)],lambda _: {'jobs':[1],'ids':[]})
