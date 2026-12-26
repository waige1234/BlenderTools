"""用静止世界轴表达相对父级的旋转增量。只允许平移根和至多两层旋转。"""

from collections import Counter
from math import dist

from ._rotation_sampling import _unit


def multiply(a, b):
    w, x, y, z = a
    s, u, v, r = b
    return _unit((w*s-x*u-y*v-z*r, w*u+x*s+y*r-z*v,
                  w*v-x*r+y*s+z*u, w*r+x*v-y*u+z*s))[0]


def relative(parent, child):
    w, x, y, z = parent
    return multiply((w, -x, -y, -z), child)


def hierarchy(parents, root, tails, heads):
    if root not in parents or parents[root] is not None or not tails or root in tails:
        return False
    children = Counter(parents.values())
    if set(tails) != parents.keys()-children.keys():
        return False
    for name, parent in parents.items():
        if name == root or parent == root:
            continue
        if parents.get(parent) != root or heads is None or name not in heads:
            return False
        # 中段的末端由唯一相连的子骨头确定，禁止多子骨及无长度的中段。
        if children[parent] != 1 or dist(heads[name], heads[parent]) <= 1e-8:
            return False
    return True
