"""Trusted local geometry for the articulated benchmark."""
import build123d as cad


def build(params):
    return {
        "base": cad.Box(60, 40, 10).moved(cad.Location((0, 0, 5))),
        "flag": cad.Box(2, 30, 40).moved(cad.Location((20, 0, 32))),
    }
