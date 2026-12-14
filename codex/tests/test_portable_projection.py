"""Coverage, interpolation and texture projection invariants for the CPU rasterizer."""
from __future__ import annotations

import numpy as np

from emesh.projection import Camera, raster, _fit_2d, _iou


def test_raster_is_winding_independent_and_interpolates_centres():
    points = np.array([[0,0],[11,0],[11,8],[0,8]],float)
    faces = np.array([[0,1,2],[0,2,3]])
    for indices in (faces, faces[:,::-1]):
        hits = np.zeros((8,11),bool)
        for (y,x),ids,abc in raster(points, indices, 11, 8):
            value = np.einsum("ni,nij->nj",abc,points[ids])
            assert np.allclose(value, np.column_stack((x+.5,y+.5)))
            assert np.allclose(abc.sum(1),1)
            hits[y,x] = True
        assert hits.all()


def test_projection_clip_and_degenerate_triangles():
    positions = np.array([[-10,-10],[28,0],[0,28],[7,7]])
    faces = np.array([[0,1,2],[3,3,3]])
    hits = np.zeros((7,13),bool)
    for (y,x),ids,abc in raster(positions,faces,13,7):
        assert np.isfinite(abc).all()
        assert 3 not in ids
        hits[y,x] = True
    assert hits.all()


def test_projected_outline_is_independent_of_model_units():
    box = np.array([[-.75,-1,0],[.75,1,0]])
    for scale in (.01,1,10):
        cam = Camera([0,0,0],2*scale,0,0,30)
        assert _fit_2d(cam,box*scale,(10,10,160,210))
        x,y,z = cam.pixels(box*scale)
        assert np.allclose(x,[10,160])
        assert np.allclose(y,[210,10])
        assert np.all(z>0)
