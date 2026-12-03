"""Hourly occupancy intersects the requested period, independent of entry-date journal filtering."""
from datetime import timedelta
import pytest
from tests.conftest import T0
from tests.test_parking import _setup, _close


@pytest.mark.parametrize('day, expected_hour', [(0,0),(1,23)])
def test_overnight_session_is_clipped_to_selected_day(clients, day, expected_hour):
    admin, z = _setup(clients)
    # T0 is 09:00 local; cross local midnight with one hour of parking.
    start = T0+timedelta(days=day,hours=14,minutes=30)
    _close(admin,z,'overnight',60,t0=start)
    result = admin.get('/api/v1/parking/analytics',params={'from':'2026-11-29','to':'2026-11-29'}).json()
    nonzero = {r['hour']:r['avg_occupied'] for r in result['by_hour'] if r['avg_occupied']}
    assert nonzero == {expected_hour:.5}
