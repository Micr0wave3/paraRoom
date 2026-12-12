/* Grid A* for router.py, loaded with ctypes (the Python version in router.py is the reference
 * and the fallback). Same moves, costs and rules:
 *   state = cell index * 9 + arrival direction (8 = none / after a via)
 *   8 directions, no turns of 135 degrees or more, turn penalties 0.2 (45) / 0.8 (90),
 *   F.Cu moves must be allowed by dirmask (escape lanes), diagonal moves need both corner cells
 *   free, vias only after a planar move, optional per-cell and per-via extra costs.
 * Build: gcc -O2 -shared -static-libgcc -o astar.dll astar.c
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif

typedef struct {
    float f, g;
    int32_t s;
} node_t;

static node_t *heap;
static size_t hn, hcap;
static float *gbest;
static int32_t *parent;
static uint32_t *gen;
static uint32_t curgen;
static size_t nstates;

static int push(float f, float g, int32_t s)
{
    if (hn == hcap) {
        size_t nc = hcap ? hcap * 2 : (1u << 16);
        node_t *nh = (node_t *)realloc(heap, nc * sizeof(node_t));
        if (!nh)
            return 0;
        heap = nh;
        hcap = nc;
    }
    size_t i = hn++;
    while (i) {
        size_t p = (i - 1) / 2;
        if (heap[p].f < f || (heap[p].f == f && heap[p].g >= g))
            break;
        heap[i] = heap[p];
        i = p;
    }
    heap[i].f = f;
    heap[i].g = g;
    heap[i].s = s;
    return 1;
}

static node_t pop(void)
{
    node_t top = heap[0];
    node_t last = heap[--hn];
    size_t i = 0;
    for (;;) {
        size_t c = 2 * i + 1;
        if (c >= hn)
            break;
        if (c + 1 < hn && (heap[c + 1].f < heap[c].f || (heap[c + 1].f == heap[c].f && heap[c + 1].g > heap[c].g)))
            c++;
        if (last.f < heap[c].f || (last.f == heap[c].f && last.g >= heap[c].g))
            break;
        heap[i] = heap[c];
        i = c;
    }
    if (hn)
        heap[i] = last;
    return top;
}

static float octile(int x, int y, int gx, int gy)
{
    int dx = x > gx ? x - gx : gx - x;
    int dy = y > gy ? y - gy : gy - y;
    return dx > dy ? (float)dx + 0.4142f * (float)dy : (float)dy + 0.4142f * (float)dx;
}

static const int DX[8] = {1, 1, 0, -1, -1, -1, 0, 1};
static const int DY[8] = {0, 1, 1, 1, 0, -1, -1, -1};
static const float BASE[8] = {1.0f, 1.41421356f, 1.0f, 1.41421356f, 1.0f, 1.41421356f, 1.0f, 1.41421356f};

/* Returns the path length (cells written to path, source first), -1 when the expansion budget
 * ran out, -2 when no path exists, -3 when the path does not fit, -4 on allocation failure. */
EXPORT int astar(int NX, int NY, int NL,
                 const uint8_t *blk, const uint8_t *viaok, const uint8_t *dirmask,
                 const float *cost, const float *vcost, const uint8_t *target,
                 const int32_t *src, int nsrc, int gx, int gy,
                 const float *lcost, float hw, float via_cost, int max_expand,
                 int32_t *path, int path_cap, int *expanded_out)
{
    const int NXY = NX * NY;
    const size_t need = (size_t)NL * (size_t)NXY * 9u;
    if (need > nstates) {
        free(gbest);
        free(parent);
        free(gen);
        gbest = (float *)malloc(need * sizeof(float));
        parent = (int32_t *)malloc(need * sizeof(int32_t));
        gen = (uint32_t *)calloc(need, sizeof(uint32_t));
        if (!gbest || !parent || !gen) {
            nstates = 0;
            return -4;
        }
        nstates = need;
        curgen = 0;
    }
    if (++curgen == 0) {
        memset(gen, 0, nstates * sizeof(uint32_t));
        curgen = 1;
    }
    float hmin = lcost[0];
    for (int l = 1; l < NL; l++)
        if (lcost[l] < hmin)
            hmin = lcost[l];
    hmin *= hw;

    hn = 0;
    for (int i = 0; i < nsrc; i++) {
        int s = src[i];
        int r = s % NXY;
        int32_t key = s * 9 + 8;
        gen[key] = curgen;
        gbest[key] = 0.0f;
        parent[key] = -1;
        if (!push(octile(r % NX, r / NX, gx, gy) * hmin, 0.0f, key))
            return -4;
    }
    int expanded = 0;
    while (hn) {
        node_t nd = pop();
        int32_t key = nd.s;
        float gc = nd.g;
        if (gbest[key] < gc)
            continue;
        int idx = key / 9, d = key % 9;
        if (target[idx]) {
            int n = 0;
            for (int32_t k = key; k >= 0; k = parent[k])
                n++;
            if (n > path_cap)
                return -3;
            int i = n;
            for (int32_t k = key; k >= 0; k = parent[k])
                path[--i] = k / 9;
            if (expanded_out)
                *expanded_out = expanded;
            return n;
        }
        if (++expanded > max_expand) {
            if (expanded_out)
                *expanded_out = expanded;
            return -1;
        }
        int l = idx / NXY, r = idx % NXY;
        int y = r / NX, x = r % NX;
        float lc = lcost[l];
        unsigned dm = l == 0 ? dirmask[r] : 0xFFu;
        for (int k = 0; k < 8; k++) {
            int dx = DX[k], dy = DY[k];
            int x2 = x + dx, y2 = y + dy;
            if (x2 < 0 || y2 < 0 || x2 >= NX || y2 >= NY)
                continue;
            int r2 = r + dy * NX + dx;
            if (l == 0 && !((dm >> k) & (dirmask[r2] >> k) & 1u))
                continue;
            int idx2 = idx + dy * NX + dx;
            int tg = target[idx2];
            if (blk[idx2] && !tg)
                continue;
            if (dx && dy && (blk[idx + dx] || blk[idx + dy * NX]) && !tg)
                continue;
            float nc;
            if (d != 8 && k != d) {
                int t = (k - d) & 7;
                t = t <= 4 ? t : 8 - t;
                if (t >= 3)
                    continue;
                nc = gc + BASE[k] * lc + (t == 1 ? 0.2f : 0.8f);
            } else {
                nc = gc + BASE[k] * lc;
            }
            if (cost) {
                nc += cost[idx2];
                if (dx && dy) {
                    float c1 = cost[idx + dx], c2 = cost[idx + dy * NX];
                    nc += c1 > c2 ? c1 : c2;
                }
            }
            int32_t k2 = idx2 * 9 + k;
            if (gen[k2] != curgen || nc < gbest[k2]) {
                gen[k2] = curgen;
                gbest[k2] = nc;
                parent[k2] = key;
                if (!push(nc + octile(x2, y2, gx, gy) * hmin, nc, k2))
                    return -4;
            }
        }
        if (viaok[r] && d != 8) {
            float vc = via_cost + (vcost ? vcost[r] : 0.0f);
            for (int l2 = 0; l2 < NL; l2++) {
                if (l2 == l)
                    continue;
                int idx2 = l2 * NXY + r;
                if (blk[idx2])
                    continue;
                float nc = gc + vc;
                int32_t k2 = idx2 * 9 + 8;
                if (gen[k2] != curgen || nc < gbest[k2]) {
                    gen[k2] = curgen;
                    gbest[k2] = nc;
                    parent[k2] = key;
                    if (!push(nc + (nd.f - gc), nc, k2))
                        return -4;
                }
            }
        }
    }
    if (expanded_out)
        *expanded_out = expanded;
    return -2;
}
