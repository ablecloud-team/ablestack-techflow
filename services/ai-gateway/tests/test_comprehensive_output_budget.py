import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.store import MemoryStore
from app.provider import ContextChunk, ComprehensiveResponsesRequest, LogArtifact
from app.responses import OpenAIResponsesAdapter, ResponsesProviderError


def report(artifacts=(), citation='chunk-1'):
    return json.dumps({'state':'ANSWERED','summary':'근거를 바탕으로 확인 방법을 안내합니다.',
        'observedFacts':[],'diagnoses':[],'recommendedActions':['상태를 조회합니다.'],
        'unknowns':[],'confidence':'MEDIUM','citationsUsed':[citation],
        'artifactEvidence':[{'artifactId':a.artifact_id,'finding':'합성 자료','region':'line 1'} for a in artifacts],
        'currentAssessment':'INSUFFICIENT_EVIDENCE','previewAssessment':'NOT_APPLICABLE',
        'previewGuidance':None,'abstainReason':None})


def response(text, status='completed', reason=None):
    return SimpleNamespace(output_text=text,status=status,
        incomplete_details=SimpleNamespace(reason=reason) if reason else None,
        model='test-model',id='test-response',_request_id='test-request',
        usage=SimpleNamespace(input_tokens=10,output_tokens=20))


class Sequence:
    def __init__(self, rows):self.rows=list(rows);self.calls=[]
    def create(self, **kwargs):self.calls.append(kwargs);return self.rows.pop(0)


class ComprehensiveOutputBudgetTests(unittest.TestCase):
    def setup_request(self, rows, artifacts=()):
        sequence=Sequence(rows)
        adapter=OpenAIResponsesAdapter('unused','unused',client=SimpleNamespace(responses=sequence))
        chunk=ContextChunk('chunk-1','D0','synthetic','main','a'*40,'example.py','reviewed evidence')
        request=ComprehensiveResponsesRequest('probe','스냅샷 조회 방법',context=(chunk,),artifacts=artifacts)
        return adapter,request,sequence

    def test_truncated_json_gets_one_larger_fresh_attempt_with_safety_contract_unchanged(self):
        partial='{"state":"ANSWERED","summary":"DO-NOT-COPY-PARTIAL'
        adapter,request,seq=self.setup_request([response(partial,'incomplete','max_output_tokens'),response(report())])
        result=adapter.generate_comprehensive(request)
        self.assertEqual('ANSWERED',result.report['state'])
        self.assertEqual([5000,10000],[c['max_output_tokens'] for c in seq.calls])
        self.assertEqual(seq.calls[0]['input'][1],seq.calls[1]['input'][1])
        self.assertNotIn('DO-NOT-COPY-PARTIAL',str(seq.calls[1]['input']))
        for call in seq.calls:
            self.assertFalse(call['store']);self.assertFalse(call['background']);self.assertFalse(call['stream'])
            self.assertEqual([],call['tools']);self.assertTrue(call['text']['format']['strict'])

    def test_incomplete_valid_looking_json_is_not_accepted_and_budget_does_not_loop(self):
        adapter,request,seq=self.setup_request([response(report(),'incomplete','max_output_tokens')]*3)
        with self.assertRaises(ResponsesProviderError) as cm:adapter.generate_comprehensive(request)
        self.assertEqual('PROVIDER_OUTPUT_LIMIT',cm.exception.code)
        self.assertEqual('MANUAL_REVIEW',cm.exception.failure_class)
        self.assertEqual('test-request',cm.exception.request_id)
        self.assertEqual([5000,10000],[c['max_output_tokens'] for c in seq.calls])
        self.assertNotIn('근거',str(cm.exception))

    def test_non_token_incomplete_and_unfinished_status_are_not_budget_bypasses(self):
        for status,reason in (('incomplete','content_filter'),('failed',None),('cancelled',None),(None,None)):
            adapter,request,seq=self.setup_request([response(report(),status,reason)])
            with self.assertRaises(ResponsesProviderError) as cm:adapter.generate_comprehensive(request)
            self.assertEqual('PROVIDER_INVALID_RESPONSE',cm.exception.code)
            self.assertEqual(1,len(seq.calls))
            self.assertEqual(5000,seq.calls[0]['max_output_tokens'])

    def test_normal_success_retains_original_budget_and_one_call(self):
        adapter,request,seq=self.setup_request([response(report())])
        adapter.generate_comprehensive(request)
        self.assertEqual([5000],[c['max_output_tokens'] for c in seq.calls])

    def test_unknown_evidence_retry_does_not_raise_budget_or_skip_validation(self):
        adapter,request,seq=self.setup_request([response(report(citation='unknown'))]*2)
        with self.assertRaises(ResponsesProviderError) as cm:adapter.generate_comprehensive(request)
        self.assertEqual('PROVIDER_INVALID_RESPONSE',cm.exception.code)
        self.assertEqual([5000,5000],[c['max_output_tokens'] for c in seq.calls])

    def test_artifact_heavy_request_has_explicit_16000_retry_ceiling(self):
        artifacts=tuple(LogArtifact('artifact-'+str(i),'text/plain','a'*64,'line',1,4,False,0) for i in range(6))
        adapter,request,seq=self.setup_request([response('','incomplete','max_output_tokens'),response(report(artifacts))],artifacts)
        adapter.generate_comprehensive(request)
        self.assertEqual([8000,16000],[c['max_output_tokens'] for c in seq.calls])

    def test_larger_budget_still_rejects_unknown_or_missing_artifact_evidence(self):
        for artifacts in ((),tuple(LogArtifact('artifact-'+str(i),'text/plain','a'*64,'line',1,4,False,0) for i in range(6))):
            invalid=report(artifacts[:-1]) if artifacts else report(citation='unknown')
            adapter,request,seq=self.setup_request([response('','incomplete','max_output_tokens'),response(invalid)],artifacts)
            with self.assertRaises(ResponsesProviderError) as cm:adapter.generate_comprehensive(request)
            self.assertEqual('PROVIDER_INVALID_RESPONSE',cm.exception.code)
            self.assertEqual(2,len(seq.calls))

    def test_exhausted_budget_is_exposed_as_sanitized_manual_review_in_query_api(self):
        adapter,request,seq=self.setup_request([response(report(),'incomplete','max_output_tokens')]*2)
        client=TestClient(create_app(Settings(),MemoryStore(),responses_adapter=adapter))
        with patch('app.main.context_from_results',return_value=request.context):
            r=client.post('/v1/assist/query',json={'queryId':str(uuid4()),'actorId':'synthetic',
                'question':'스냅샷 조회 방법','productVersion':'diplo'},headers={'X-Correlation-Id':'output-budget-test'})
        self.assertEqual(200,r.status_code,r.text)
        data=r.json()['data']
        self.assertEqual('FAILED',data['state'])
        self.assertEqual('PROVIDER_OUTPUT_LIMIT',data['errorCode'])
        self.assertEqual('MANUAL_REVIEW',data['failureClass'])
        self.assertNotIn('근거를 바탕',r.text)
