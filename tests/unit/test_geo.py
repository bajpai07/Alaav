import pytest
from alaav.geo import haversine_km


def test_one_degree_of_longitude_at_equator():
    assert haversine_km(0, 0, 0, 1) == pytest.approx(111.195, abs=0.01)


def test_zero_and_symmetry_and_known_delhi_pair():
    assert haversine_km(28.6, 77.2, 28.6, 77.2) == 0
    a, b = (28.6315, 77.2167), (28.6129, 77.2295)           # Connaught Place -> India Gate (approx)
    assert haversine_km(*a, *b) == pytest.approx(haversine_km(*b, *a))
    assert 2.0 < haversine_km(*a, *b) < 2.8


def test_antipodal_is_half_circumference():
    assert haversine_km(0, 0, 0, 180) == pytest.approx(20015.1, abs=1)
