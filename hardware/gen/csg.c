/* Polygon-soup boolean operations on closed polyhedra (BSP trees).
 *
 * A port of csg.js by Evan Wallace (MIT licence): every solid is a list of convex planar polygons
 * (outward normals, counter-clockwise seen from outside). union / subtract / intersect clip the two
 * BSP trees against each other. The result is again a convex-polygon soup; tools/solid.py welds it,
 * removes T-junctions and merges coplanar fragments into B-rep faces.
 *
 * Built by solid.py:  gcc -O2 -shared -static-libgcc -o csg.dll csg.c
 * The work runs on a thread with a 512 MB stack because the BSP recursion can be deep.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

#define EPS 1e-5

typedef struct { double x, y, z; } V3;
typedef struct { V3 n; double w; } Plane;
typedef struct { int n; V3 *v; Plane p; } Poly;
typedef struct { Poly *a; int n, cap; } PList;
typedef struct Node { Plane plane; int has; struct Node *front, *back; PList polys; } Node;

static void pl_push(PList *l, Poly p)
{
    if (l->n == l->cap) {
        l->cap = l->cap ? l->cap * 2 : 16;
        l->a = (Poly *)realloc(l->a, (size_t)l->cap * sizeof(Poly));
    }
    l->a[l->n++] = p;
}

static void pl_cat(PList *dst, PList *src)
{
    for (int i = 0; i < src->n; i++)
        pl_push(dst, src->a[i]);
    free(src->a);
    src->a = NULL;
    src->n = src->cap = 0;
}

static void pl_free(PList *l)
{
    for (int i = 0; i < l->n; i++)
        free(l->a[i].v);
    free(l->a);
    l->a = NULL;
    l->n = l->cap = 0;
}

static Poly poly_copy(const Poly *p)
{
    Poly q = *p;
    q.v = (V3 *)malloc((size_t)p->n * sizeof(V3));
    memcpy(q.v, p->v, (size_t)p->n * sizeof(V3));
    return q;
}

static double dot(V3 a, V3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }

static Plane newell(const V3 *v, int n)
{
    Plane p = {{0, 0, 0}, 0};
    V3 c = {0, 0, 0};
    for (int i = 0; i < n; i++) {
        V3 a = v[i], b = v[(i + 1) % n];
        p.n.x += (a.y - b.y) * (a.z + b.z);
        p.n.y += (a.z - b.z) * (a.x + b.x);
        p.n.z += (a.x - b.x) * (a.y + b.y);
        c.x += a.x;
        c.y += a.y;
        c.z += a.z;
    }
    double l = sqrt(dot(p.n, p.n));
    if (l > 0) {
        p.n.x /= l;
        p.n.y /= l;
        p.n.z /= l;
    }
    c.x /= n;
    c.y /= n;
    c.z /= n;
    p.w = dot(p.n, c);
    return p;
}

enum { COPLANAR = 0, FRONT = 1, BACK = 2, SPANNING = 3 };

/* Consumes *poly: it ends up in exactly one of the lists, or is split and freed. */
static void split(const Plane *pl, Poly *poly, PList *cf, PList *cb, PList *f, PList *b)
{
    int n = poly->n, ptype = 0;
    int *types = (int *)malloc((size_t)n * sizeof(int));
    for (int i = 0; i < n; i++) {
        double t = dot(pl->n, poly->v[i]) - pl->w;
        int ty = t < -EPS ? BACK : (t > EPS ? FRONT : COPLANAR);
        ptype |= ty;
        types[i] = ty;
    }
    switch (ptype) {
    case COPLANAR:
        pl_push(dot(pl->n, poly->p.n) > 0 ? cf : cb, *poly);
        break;
    case FRONT:
        pl_push(f, *poly);
        break;
    case BACK:
        pl_push(b, *poly);
        break;
    default: {
        V3 *fv = (V3 *)malloc((size_t)(n + 2) * sizeof(V3));
        V3 *bv = (V3 *)malloc((size_t)(n + 2) * sizeof(V3));
        int nf = 0, nb = 0;
        for (int i = 0; i < n; i++) {
            int j = (i + 1) % n;
            int ti = types[i], tj = types[j];
            V3 vi = poly->v[i], vj = poly->v[j];
            if (ti != BACK)
                fv[nf++] = vi;
            if (ti != FRONT)
                bv[nb++] = vi;
            if ((ti | tj) == SPANNING) {
                V3 d = {vj.x - vi.x, vj.y - vi.y, vj.z - vi.z};
                double t = (pl->w - dot(pl->n, vi)) / dot(pl->n, d);
                V3 v = {vi.x + d.x * t, vi.y + d.y * t, vi.z + d.z * t};
                fv[nf++] = v;
                bv[nb++] = v;
            }
        }
        if (nf >= 3) {
            Poly q = {nf, fv, poly->p};
            pl_push(f, q);
        } else {
            free(fv);
        }
        if (nb >= 3) {
            Poly q = {nb, bv, poly->p};
            pl_push(b, q);
        } else {
            free(bv);
        }
        free(poly->v);
        break;
    }
    }
    free(types);
}

static void build(Node *node, PList *list)
{
    if (!list->n) {
        free(list->a);
        return;
    }
    if (!node->has) {
        node->plane = list->a[list->n / 2].p;      /* middle polygon: avoids sorted-input worst cases */
        node->has = 1;
    }
    PList f = {0}, b = {0};
    for (int i = 0; i < list->n; i++)
        split(&node->plane, &list->a[i], &node->polys, &node->polys, &f, &b);
    free(list->a);
    list->a = NULL;
    list->n = list->cap = 0;
    if (f.n) {
        if (!node->front)
            node->front = (Node *)calloc(1, sizeof(Node));
        build(node->front, &f);
    }
    if (b.n) {
        if (!node->back)
            node->back = (Node *)calloc(1, sizeof(Node));
        build(node->back, &b);
    }
}

/* Consumes *list, returns the parts outside the solid of `node`. */
static PList clip(Node *node, PList *list)
{
    if (!node->has) {
        PList r = *list;
        list->a = NULL;
        list->n = list->cap = 0;
        return r;
    }
    PList f = {0}, b = {0};
    for (int i = 0; i < list->n; i++)
        split(&node->plane, &list->a[i], &f, &b, &f, &b);
    free(list->a);
    list->a = NULL;
    list->n = list->cap = 0;
    if (node->front)
        f = clip(node->front, &f);
    if (node->back)
        b = clip(node->back, &b);
    else
        pl_free(&b);
    pl_cat(&f, &b);
    return f;
}

static void clip_to(Node *node, Node *bsp)
{
    node->polys = clip(bsp, &node->polys);
    if (node->front)
        clip_to(node->front, bsp);
    if (node->back)
        clip_to(node->back, bsp);
}

static void invert(Node *node)
{
    for (int i = 0; i < node->polys.n; i++) {
        Poly *p = &node->polys.a[i];
        for (int a = 0, b = p->n - 1; a < b; a++, b--) {
            V3 t = p->v[a];
            p->v[a] = p->v[b];
            p->v[b] = t;
        }
        p->p.n.x = -p->p.n.x;
        p->p.n.y = -p->p.n.y;
        p->p.n.z = -p->p.n.z;
        p->p.w = -p->p.w;
    }
    node->plane.n.x = -node->plane.n.x;
    node->plane.n.y = -node->plane.n.y;
    node->plane.n.z = -node->plane.n.z;
    node->plane.w = -node->plane.w;
    if (node->front)
        invert(node->front);
    if (node->back)
        invert(node->back);
    Node *t = node->front;
    node->front = node->back;
    node->back = t;
}

static void all_polys(Node *node, PList *out)
{
    for (int i = 0; i < node->polys.n; i++)
        pl_push(out, poly_copy(&node->polys.a[i]));
    if (node->front)
        all_polys(node->front, out);
    if (node->back)
        all_polys(node->back, out);
}

static void free_tree(Node *node)
{
    if (!node)
        return;
    free_tree(node->front);
    free_tree(node->back);
    pl_free(&node->polys);
    free(node);
}

static PList load(int np, const int *cnt, const double *v)
{
    PList l = {0};
    size_t k = 0;
    for (int i = 0; i < np; i++) {
        Poly p;
        p.n = cnt[i];
        p.v = (V3 *)malloc((size_t)p.n * sizeof(V3));
        for (int j = 0; j < p.n; j++, k++) {
            p.v[j].x = v[3 * k];
            p.v[j].y = v[3 * k + 1];
            p.v[j].z = v[3 * k + 2];
        }
        p.p = newell(p.v, p.n);
        pl_push(&l, p);
    }
    return l;
}

typedef struct {
    int op;
    PList a, b;
    PList out;
} Job;

static DWORD WINAPI run(LPVOID arg)
{
    Job *j = (Job *)arg;
    Node *A = (Node *)calloc(1, sizeof(Node));
    Node *B = (Node *)calloc(1, sizeof(Node));
    build(A, &j->a);
    build(B, &j->b);
    PList tmp = {0};
    switch (j->op) {
    case 0: /* union */
        clip_to(A, B);
        clip_to(B, A);
        invert(B);
        clip_to(B, A);
        invert(B);
        all_polys(B, &tmp);
        build(A, &tmp);
        break;
    case 1: /* subtract */
        invert(A);
        clip_to(A, B);
        clip_to(B, A);
        invert(B);
        clip_to(B, A);
        invert(B);
        all_polys(B, &tmp);
        build(A, &tmp);
        invert(A);
        break;
    default: /* intersect */
        invert(A);
        clip_to(B, A);
        invert(B);
        clip_to(A, B);
        clip_to(B, A);
        all_polys(B, &tmp);
        build(A, &tmp);
        invert(A);
        break;
    }
    all_polys(A, &j->out);
    free_tree(A);
    free_tree(B);
    return 0;
}

/* op: 0 union, 1 subtract (a - b), 2 intersect. Returns a handle for csg_get / csg_release. */
__declspec(dllexport) void *csg_op(int op, int na, const int *acnt, const double *av,
                                   int nb, const int *bcnt, const double *bv, int *npoly, int *nvert)
{
    Job *j = (Job *)calloc(1, sizeof(Job));
    j->op = op;
    j->a = load(na, acnt, av);
    j->b = load(nb, bcnt, bv);
    HANDLE th = CreateThread(NULL, (SIZE_T)512 << 20, run, j, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    WaitForSingleObject(th, INFINITE);
    CloseHandle(th);
    int nv = 0;
    for (int i = 0; i < j->out.n; i++)
        nv += j->out.a[i].n;
    *npoly = j->out.n;
    *nvert = nv;
    return j;
}

__declspec(dllexport) void csg_get(void *h, int *cnt, double *v)
{
    Job *j = (Job *)h;
    size_t k = 0;
    for (int i = 0; i < j->out.n; i++) {
        Poly *p = &j->out.a[i];
        cnt[i] = p->n;
        for (int q = 0; q < p->n; q++, k++) {
            v[3 * k] = p->v[q].x;
            v[3 * k + 1] = p->v[q].y;
            v[3 * k + 2] = p->v[q].z;
        }
    }
}

/* Point-in-solid test against the BSP of one closed solid: out[i] = 1 inside, 0 outside.
 * csg.js trees are solid-leaf BSPs: falling off a back child means inside, off a front child outside. */
static int inside(Node *n, V3 p)
{
    while (n && n->has) {
        double t = dot(n->plane.n, p) - n->plane.w;
        if (t >= 0) {
            if (!n->front)
                return 0;
            n = n->front;
        } else {
            if (!n->back)
                return 1;
            n = n->back;
        }
    }
    return 0;
}

typedef struct {
    PList a;
    int np;
    const double *pts;
    unsigned char *out;
} CJob;

static DWORD WINAPI run_classify(LPVOID arg)
{
    CJob *j = (CJob *)arg;
    Node *A = (Node *)calloc(1, sizeof(Node));
    build(A, &j->a);
    for (int i = 0; i < j->np; i++) {
        V3 p = {j->pts[3 * i], j->pts[3 * i + 1], j->pts[3 * i + 2]};
        j->out[i] = (unsigned char)inside(A, p);
    }
    free_tree(A);
    return 0;
}

__declspec(dllexport) void csg_classify(int na, const int *acnt, const double *av, int np, const double *pts,
                                        unsigned char *out)
{
    CJob j;
    j.a = load(na, acnt, av);
    j.np = np;
    j.pts = pts;
    j.out = out;
    HANDLE th = CreateThread(NULL, (SIZE_T)512 << 20, run_classify, &j, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    WaitForSingleObject(th, INFINITE);
    CloseHandle(th);
}

__declspec(dllexport) void csg_release(void *h)
{
    Job *j = (Job *)h;
    pl_free(&j->out);
    free(j);
}
