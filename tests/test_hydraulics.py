from hydraulics import NODES,PIPES,solve,run_experiment

def test_demo_computes_physics():
    out=run_experiment()
    assert len(out['nodes'])==15
    assert len(out['pipes'])==27
    assert out['before']['leak_lps']>0
    assert abs(out['options'][1]['result']['leak_lps'])<.0001
    assert out['before']['balance_error']<.1
    assert 0<=out['before']['service_pct']<=100
    assert out['recommended'] in [s['id'] for s in out['options']]
    assert len(out['sensor_design']['optimized'])==8
    assert len(set(out['sensor_design']['optimized']))==8

def test_emergency_scenarios_do_not_crash():
    for pipe in ['P01','P03','P12','P17','P25']:
        for head in [45,54,70]:
            out=run_experiment(fault=pipe,source_head=head,leak_lps=17,sensor_count=7)
            assert 0<=out['before']['weighted_service_pct']<=100
            assert out['before']['balance_error']<2
            for strategy in out['options']:
                assert 0<=strategy['result']['service_pct']<=100

def test_closed_pipe_has_zero_flow():
    run=solve(fault='P17',leak_lps=15,source_head=55,closed=['P17'])
    assert run['pipe_flows']['P17']==0
    assert run['leak_lps']==0
