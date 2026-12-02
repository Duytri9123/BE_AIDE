import copy
import unittest
from unittest.mock import patch

from app.services.customer_equipment_information import public_view_id
from app.services.price_row_cad_detail import linked_cad_for_row,row_configuration_digest


class AbbOrderCodeCadTests(unittest.TestCase):
    def setUp(self):
        policy_patch=patch('app.services.abb_selected_source.policy',return_value={})
        policy_patch.start();self.addCleanup(policy_patch.stop)
        self.row={'id':'abb:test','brand':'ABB','sku':'2CDS271001R0164',
                  'item_name':'S201M-C16 1P 16A','category':'MCB',
                  'source_sha256':'verified','specifications':{'Số cực':'1P'}}
        self.device={'id':'device','brand':'ABB','product_code':'S201M','spec':{'so_cuc':'1P'},
                     'views':[{'id':'one','model_codes':['S201M']},{'id':'two','model_codes':['S202M']}]}
        self.bind()

    def bind(self):
        self.device['catalog_references']={'row_links_reviewed':True,'options':[{
            'source_row_id':self.row['id'],'source_row_configuration_sha256':row_configuration_digest(self.row),
            'reviewed_device_model':self.device['product_code'],'reviewed_device_poles':'1P',
            'geometry_compatibility_review':{'source_model':self.device['product_code']}}]}

    def linked(self):
        public={'id':'device','views':[{'id':public_view_id(v['id'])} for v in self.device['views']]}
        with patch('app.services.price_row_cad_detail.customer_device',return_value=copy.deepcopy(public)):
            return linked_cad_for_row(self.row,[self.device])

    def test_order_code_selects_exact_model_from_item_name(self):
        result=self.linked()
        self.assertEqual(result[0]['selected_model'],'S201M')
        self.assertEqual(result[0]['views'],[{'id':public_view_id('one')}])

    def test_hash_bound_geometry_review_resolves_printed_alias(self):
        self.row['item_name']='TA80DU-42M';self.device['product_code']='TA80-DU'
        self.device['views'][0]['model_codes']=['TA80-DU'];self.bind()
        self.assertEqual(self.linked()[0]['selected_model'],'TA80-DU')

    def test_changed_row_cannot_reuse_reviewed_geometry(self):
        self.row['specifications']['Số cực']='2P'
        self.assertEqual(self.linked(),[])

    def test_unreviewed_alias_does_not_select_a_view(self):
        self.row['item_name']='TA80DU-42M';self.device['product_code']='TA80-DU'
        self.device['views'][0]['model_codes']=['TA80-DU'];self.bind()
        self.device['catalog_references']['row_links_reviewed']=False
        self.assertEqual(self.linked(),[])


class AbbSelectedSourceTests(unittest.TestCase):
    def setUp(self):
        self.rule={'source_url':'https://example.test/selected.pdf','profiles':{'kept':{
            'model':'S201M','poles':'1P','specifications':{'so_cuc':'1P'},'row_ids':['row']}}}
        scoped=patch('app.services.abb_selected_source.policy',return_value=self.rule)
        scoped.start();self.addCleanup(scoped.stop)

    def test_unlisted_abb_cad_is_not_published(self):
        from app.services.catalog_publication_policy import public_device_allowed
        self.assertFalse(public_device_allowed({'id':'old','brand':'ABB','product_code':'OLD'}))
        self.assertTrue(public_device_allowed({'id':'kept','brand':'ABB','product_code':'S201M'}))

    def test_sanitizer_keeps_only_selected_pdf_facts(self):
        from app.services.abb_selected_source import sanitize
        device={'id':'kept','brand':'ABB','size':{'ngang':81},'spec':{'depth':'unknown source'},
            'catalog_references':{'options':[
                {'brand':'ABB','source_row_id':'row','source_url':self.rule['source_url']},
                {'brand':'ABB','source_row_id':'old','source_url':'https://seller.test'},
                {'brand':'CHINT','source_row_id':'foreign','source_url':self.rule['source_url']}]},
            'views':[{'id':'front','spec':{'current':'63A'},'source_info':{'old':'fact'}}]}
        clean=sanitize(device)
        self.assertEqual(clean['spec'],{'so_cuc':'1P'})
        self.assertNotIn('size',clean)
        self.assertEqual(len(clean['catalog_references']['options']),1)
        self.assertTrue(clean['catalog_references']['reference_only'])
        self.assertNotIn('spec',clean['views'][0])
        self.assertFalse(clean['installation_review']['release_ready'])
        self.assertIn('size',device)  # Never mutate another caller's snapshot.

    def test_other_manufacturer_is_unchanged(self):
        from app.services.abb_selected_source import sanitize,allowed
        device={'id':'other','brand':'LS Electric','spec':{'width':'50'}}
        self.assertIs(sanitize(device),device)
        self.assertTrue(allowed(device))

    def test_stale_snapshot_cannot_restore_unlisted_cad_or_dimensions(self):
        from app.services.abb_selected_source import sanitize_catalog
        data={'items':[{'id':'kept','brand':'ABB','category':'ABB','views':[],'size':{'ngang':81}},
                       {'id':'old','brand':'ABB','category':'ABB','views':[]}],
              'categories':[{'name':'ABB','count':2}],'total':2}
        clean=sanitize_catalog(data)
        self.assertEqual(clean['total'],1)
        self.assertEqual(clean['categories'][0]['count'],1)
        self.assertNotIn('size',clean['items'][0])

    def test_reference_cad_does_not_supply_insertion_geometry(self):
        from app.services.cad.price_device_projection import price_device_projections
        detail={'product':{'id':'price'},'cad_devices':[{'id':'kept','reference_only':True}]}
        with patch('app.services.cad.price_device_projection.price_row_detail',return_value=detail), \
             patch('app.services.cad.price_device_projection.get_equipment',side_effect=AssertionError('Must not read reference geometry')), \
             patch('app.services.cad.price_device_projection.block_package',side_effect=lambda product,candidates:candidates):
            self.assertEqual(price_device_projections('price',[],[]),[])


if __name__=='__main__':unittest.main()
