import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_shrink_resolve import fixture
from src.project.build import auto_route
from src.project.pipeline import config_check, pipeline
from src.project.wiring import audit


class PipelineE2E(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = fixture(self.root/'source',True)
        self.out = self.root/'run'

    def test_offline(self):
        library = self.root/'library'
        fixture(library,False)
        catalog = dict(R7=dict(lcsc='C1'),C1=dict(lcsc='C2'))
        config = dict(prune=dict(dropRefs=['U1']),infer=dict(clusters=True),
                      shrink=dict(catalog=catalog,libraryProject=str(library),includeReview=True),
                      defaultMechanical=True,requireAllDesignators=True,build={})
        result = pipeline(self.src,self.out,config)
        self.assertEqual(result['exitCode'],0,result)
        self.assertTrue((self.out/'summary.json').is_file())
        self.assertTrue((self.out/'resolved/resolved-replacements.json').is_file())
        self.assertTrue(Path(result['buildProject']).is_file())
        report = json.loads(Path(result['buildReport']).read_text('utf8'))
        self.assertEqual(len(report['replacedComponents']),2)
        self.assertEqual(report['outlineMode'],'mechanical')
        self.assertEqual(result['silkscreenUnresolved'],0)
        self.assertEqual(result['silkscreenPlaced'],2)
        self.assertTrue(result['shrinkResolved'])

    @patch('src.project.pipeline.export_package')
    def test_export(self,export):
        for passed in (False,True):
            export.return_value = {'pass':passed}
            out = self.root/str(passed)
            result = pipeline(self.src,out,dict(build=dict(noSchematic=True),
                                                export=dict(eda='mock',generic=True)))
            self.assertEqual(result['exitCode'],int(not passed),result)
            self.assertEqual(result['stages']['export'],'passed' if passed else 'failed')
            self.assertEqual(result['exportPassed'],passed)
            self.assertEqual(export.call_args.args[0],out/'project')
            self.assertEqual(export.call_args.kwargs['project'],Path(result['buildProject']))
            self.assertTrue((out/'mfg/export.json').is_file())

    @patch('src.project.pipeline.export_package')
    @patch('src.project.pipeline.build_project')
    def test_drc_blocks_export(self,build,export):
        def failed(source,layout,out,**kwargs):
            out.mkdir()
            return dict(project=str(out/'project.eprj3'),schDrcPassed=False,routed=True)
        build.side_effect = failed
        result = pipeline(self.src,self.out,dict(build=dict(eda='mock'),export=dict(eda='mock')))
        self.assertEqual(result['failedStage'],'build')
        self.assertEqual(result['exitCode'],1)
        self.assertFalse(result['schDrcPassed'])
        self.assertEqual(result['stages']['export'],'skipped')
        export.assert_not_called()

    def test_estimates_stop_at_build(self):
        result = pipeline(self.src,self.out,dict(shrink={},build={}))
        self.assertEqual(result['failedStage'],'build',result)
        self.assertIn('resolve',result['error'])
        self.assertFalse(result['shrinkResolved'])
        self.assertEqual(result['stages']['preview'],'passed')

    def test_validation(self):
        for config in [dict(export={}),dict(defaultMechanical=1),dict(infer=dict(clusters=0)),
                       dict(shrink={},replacements='file'),dict(build=dict(routeTimeout=True)),
                       dict(shrink=dict(unknown=True)),dict(build={},export=dict(withObj=1))]:
            with self.assertRaises(ValueError):
                config_check(config)


class RoutingTest(unittest.TestCase):
    def test_neck_down(self):
        for adaptive,width,length,accepted in [(False,5,48,False),(True,5,48,True),
                                                (True,5,48.01,False),(True,4.5,20,False)]:
            profile = dict(adaptiveWidth=adaptive,widthBasis={'A':dict(widthMil=6)},pairs=[])
            line = dict(netName='A',layerId=1,width=width,startX=2,startY=5,endX=2,endY=5+length)
            result = audit([line],profile)
            self.assertEqual(result['passed'],accepted)
            self.assertEqual(result['neckDownCount'],int(accepted))
            self.assertEqual(len(result['widthViolations']),int(not accepted))
            if accepted:
                self.assertEqual(result['neckDownSegments'][0]['lengthMil'],48)

    def test_reference_planes(self):
        six = [1,15,16,17,18,2]
        for ids,ground in [(six,[15,18]),(six,[]),(six,[15]),([1,2],[]),([1,15,16,2],[15,16])]:
            protected = ids==six and ground==[15,18]
            plan = [dict(layerId=z,netName='GND') for z in ground]
            power = ids[1:-1]+[1,2]
            classes = [dict(name=n,layers=power if n.startswith('PWR') else ids)
                       for n in ('SIG','BUS','CRITICAL','PWR_2')]
            profile = dict(classes=classes,layerPlan=[dict(id=z,dir='H') for z in ids])
            client = Mock()
            client.run.side_effect = [dict(jobId='j'),dict(state='completed')]
            auto_route(client,False,1,profile,pour_plan=plan)
            sent = client.run.call_args_list[0].kwargs['classes']
            for group in sent[:3]:
                self.assertEqual(group['layers'],[1,16,17,2] if protected else ids)
            self.assertEqual(sent[-1]['layers'],[15,18,16,17,1,2] if protected else power)
