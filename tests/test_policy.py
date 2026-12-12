from pathlib import Path
import json
import unittest

from service import policy


class FixturePairing(unittest.TestCase):
    def setUp(self):
        fixture = json.loads((Path(__file__).parents[1] / 'fixtures/inputs.json').read_text())
        self.rows = [policy.validate(row) for row in fixture['rows'][:-1]]
        self.invalid = fixture['rows'][-1]
        self.request = policy.query(fixture['query'])

    def alternate(self, **changes):
        return policy.decide([self.rows[0], self.rows[2] | changes], self.request)

    def test_same_series_precedes_cheaper_cross_series(self):
        result = policy.decide(self.rows, self.request)
        self.assertEqual(result['shipment'], ['NORTH'])
        self.assertEqual(result['required'], {'clips': 16, 'rails': 8})
        self.assertEqual(result['pairings'][0]['cost_cents'], 4240)
        self.assertEqual(result['pairings'][0]['leg_blocks'], [4, 5])
        self.assertEqual(result['pairings'][0]['remaining_panel_sets'], 0)

    def test_certified_pair_route_is_shorter_in_one_direction(self):
        choice = self.alternate()['pairings'][0]
        self.assertEqual(choice['channel'], 'certified_cross_series')
        self.assertEqual(choice['blocks'], 11)
        self.assertEqual(choice['stops'], ['NORTH', 'EAST'])
        self.assertEqual(choice['leg_blocks'], [4, 5, 2])

    def test_no_cross_series_without_certificate(self):
        self.rows[0]['rail_series'] = []
        self.assertFalse(self.alternate()['used'])

    def test_shipment_ban_beats_cheap_offer(self):
        self.assertEqual(self.alternate(banned=['OLDTOWN'])['exclusions'], {'shipping_ban': 1})

    def test_overbudget_route_does_not_ship(self):
        self.assertFalse(self.alternate(location=[15, 20])['pairings'])

    def test_slot_mismatch_unavailable(self):
        self.assertFalse(self.alternate(slot='Q4')['pairings'])

    def test_clip_shortage_after_allocations(self):
        self.rows[0]['available'] -= 1
        self.assertFalse(self.alternate()['pairings'])

    def test_contradictory_warehouse_locations(self):
        self.assertEqual(self.alternate(store='NORTH')['exclusions'], {'conflicting_store_location': 2})

    def test_multiple_solutions_share_one_clip_bin(self):
        result = policy.decide(self.rows, self.request | {'limit': 3})
        self.assertEqual(result['used'], ['e-rail', 'n-clip', 'n-rail'])
        self.assertEqual(len(result['pairings']), 2)

    def test_proposed_alternative_must_have_matching_span(self):
        self.assertEqual(self.alternate(span_mm=799)['exclusions'], {'rail_span': 1})

    def test_over_allocated_stock(self):
        with self.assertRaises(ValueError):
            policy.validate(self.invalid)

    def test_empty_network(self):
        self.assertEqual(policy.decide([], self.request)['shipment'], [])
