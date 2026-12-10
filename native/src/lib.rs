//! The dHash near-match lookup of backend/duplicates.py, for the Python
//! backend to call through ctypes (backend/native.py). ctypes releases
//! Python's lock for the call, so request threads run while it works.
//!
//! Two functions, each the exact counterpart of a Python one:
//!
//! - `fv_near_pairs`: duplicates.near_pairs_uncached. Every index pair
//!   (i, j), i < j, of 64-bit values at most `threshold` bits apart. The
//!   answer is a set fixed by the values alone; multi-index hashing (four
//!   16-bit bands: two values within t bits agree within t / 4 bits on at
//!   least one band) only decides which pairs get compared. `pause` is
//!   called as often as the Python version called it (every PAUSE_EVERY
//!   buckets of each band), so the hashing worker still gives way there.
//! - `fv_stars`: duplicates._stars. The greedy split of near links into
//!   groups around a centre, with the same heap order (most unassigned
//!   neighbours first, ties to the smaller post id).
//!
//! Results are returned in buffers this library allocates; the caller
//! copies them and hands them back to `fv_free_u32` / `fv_free_i64`.

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap, HashSet};

/// duplicates.PAUSE_EVERY: buckets compared between two calls of `pause`.
pub const PAUSE_EVERY: usize = 256;

/// 16-bit masks with at most `r` bits set, as duplicates._masks.
fn masks(r: u32) -> Vec<u32> {
    (0u32..1 << 16).filter(|m| m.count_ones() <= r).collect()
}

/// The pairs, sorted. `pause` as in the module comment.
pub fn near_pairs(values: &[u64], threshold: u32, mut pause: impl FnMut()) -> Vec<(u32, u32)> {
    let r = threshold / 4;
    let masks = masks(r);
    let mut out: Vec<(u32, u32)> = Vec::new();
    // Bucket heads by band value: counting sort, so a band's buckets are
    // slices of one array.
    let mut start = vec![0u32; (1 << 16) + 1];
    let mut order = vec![0u32; values.len()];
    for shift in [0u32, 16, 32, 48] {
        start.iter_mut().for_each(|s| *s = 0);
        for v in values {
            start[((v >> shift) & 0xFFFF) as usize + 1] += 1;
        }
        for b in 0..1 << 16 {
            start[b + 1] += start[b];
        }
        let mut fill = start.clone();
        for (n, v) in values.iter().enumerate() {
            let b = ((v >> shift) & 0xFFFF) as usize;
            order[fill[b] as usize] = n as u32;
            fill[b] += 1;
        }
        let bucket = |b: usize| &order[start[b] as usize..start[b + 1] as usize];
        let mut seen = 0usize; // non-empty buckets so far in this band
        for band in 0..1usize << 16 {
            let mine = bucket(band);
            if mine.is_empty() {
                continue;
            }
            if seen % PAUSE_EVERY == 0 {
                pause();
            }
            seen += 1;
            for &m in &masks {
                let other = band ^ m as usize;
                if other < band {
                    continue; // each pair of buckets once
                }
                let theirs = bucket(other);
                if theirs.is_empty() {
                    continue;
                }
                for (x, &i) in mine.iter().enumerate() {
                    let vi = values[i as usize];
                    let rest = if other == band { &mine[x + 1..] } else { theirs };
                    for &j in rest {
                        if (vi ^ values[j as usize]).count_ones() <= threshold {
                            out.push(if i < j { (i, j) } else { (j, i) });
                        }
                    }
                }
            }
        }
    }
    out.sort_unstable();
    out.dedup();
    out
}

/// duplicates._stars: links (post a, post b, bits apart) to
/// [(centre, [(member, bits from centre)])], in the order they are made.
pub fn stars(links: &[(i64, i64, u32)]) -> Vec<(i64, Vec<(i64, u32)>)> {
    // Insertion-ordered neighbours, as Python's dicts.
    let mut index: HashMap<i64, usize> = HashMap::new();
    let mut posts: Vec<i64> = Vec::new();
    let mut near: Vec<(HashMap<i64, usize>, Vec<(i64, u32)>)> = Vec::new();
    for &(a, b, d) in links {
        for (x, y) in [(a, b), (b, a)] {
            let at = *index.entry(x).or_insert_with(|| {
                posts.push(x);
                near.push((HashMap::new(), Vec::new()));
                posts.len() - 1
            });
            let (pos, mine) = &mut near[at];
            match pos.get(&y) {
                Some(&k) => mine[k].1 = mine[k].1.min(d),
                None => {
                    pos.insert(y, mine.len());
                    mine.push((y, d.min(64)));
                }
            }
        }
    }
    let mut out = Vec::new();
    let mut taken: HashSet<i64> = HashSet::new();
    // Python's heapq of (-count, post): the smallest first.
    let mut heap: BinaryHeap<Reverse<(i64, i64)>> =
        posts.iter().enumerate().map(|(n, &p)| Reverse((-(near[n].1.len() as i64), p))).collect();
    while let Some(Reverse((n, c))) = heap.pop() {
        if taken.contains(&c) {
            continue;
        }
        let group: Vec<(i64, u32)> =
            near[index[&c]].1.iter().filter(|(q, _)| !taken.contains(q)).copied().collect();
        if group.len() as i64 != -n {
            // stale count: queue it again
            if !group.is_empty() {
                heap.push(Reverse((-(group.len() as i64), c)));
            }
            continue;
        }
        taken.insert(c);
        taken.extend(group.iter().map(|(q, _)| *q));
        out.push((c, group));
    }
    out
}

fn give<T>(v: Vec<T>, out: *mut *mut T, out_len: *mut usize) {
    let mut b = v.into_boxed_slice();
    unsafe {
        *out_len = b.len();
        *out = b.as_mut_ptr();
    }
    std::mem::forget(b);
}

unsafe fn take<T>(ptr: *mut T, len: usize) {
    if !ptr.is_null() {
        drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len)));
    }
}

/// `values[n]`, `threshold`, `pause` (may be null) → `*out` = [i0, j0, i1,
/// j1, ...], `*out_len` its length. 0 on success.
///
/// # Safety
/// `values` must point to `n` u64s; `out` and `out_len` must be writable.
#[no_mangle]
pub unsafe extern "C" fn fv_near_pairs(
    values: *const u64,
    n: usize,
    threshold: u32,
    pause: Option<extern "C" fn()>,
    out: *mut *mut u32,
    out_len: *mut usize,
) -> i32 {
    if n > u32::MAX as usize || (values.is_null() && n > 0) {
        return 1;
    }
    let values = if n == 0 { &[][..] } else { std::slice::from_raw_parts(values, n) };
    let pairs = near_pairs(values, threshold, || {
        if let Some(p) = pause {
            p()
        }
    });
    let mut flat = Vec::with_capacity(pairs.len() * 2);
    for (i, j) in pairs {
        flat.push(i);
        flat.push(j);
    }
    give(flat, out, out_len);
    0
}

/// Links as three arrays of `n` (post a, post b, bits apart) → `*out` =
/// [centre, k, member1, bits1, ..., memberk, bitsk, centre, k, ...].
///
/// # Safety
/// `a`, `b` and `d` must point to `n` values each; `out` and `out_len`
/// must be writable.
#[no_mangle]
pub unsafe extern "C" fn fv_stars(
    a: *const i64,
    b: *const i64,
    d: *const u32,
    n: usize,
    out: *mut *mut i64,
    out_len: *mut usize,
) -> i32 {
    if n > 0 && (a.is_null() || b.is_null() || d.is_null()) {
        return 1;
    }
    let links: Vec<(i64, i64, u32)> = (0..n).map(|k| (*a.add(k), *b.add(k), *d.add(k))).collect();
    let mut flat = Vec::new();
    for (c, group) in stars(&links) {
        flat.push(c);
        flat.push(group.len() as i64);
        for (q, d) in group {
            flat.push(q);
            flat.push(d as i64);
        }
    }
    give(flat, out, out_len);
    0
}

/// # Safety
/// `ptr` and `len` as `fv_near_pairs` gave them, once.
#[no_mangle]
pub unsafe extern "C" fn fv_free_u32(ptr: *mut u32, len: usize) {
    take(ptr, len)
}

/// # Safety
/// `ptr` and `len` as `fv_stars` gave them, once.
#[no_mangle]
pub unsafe extern "C" fn fv_free_i64(ptr: *mut i64, len: usize) {
    take(ptr, len)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn near_pairs_is_every_close_pair() {
        let mut x: u64 = 0x9E3779B97F4A7C15;
        let mut values = Vec::new();
        for n in 0..2000u64 {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            values.push(if n % 3 == 0 { values.last().copied().unwrap_or(x) ^ (1 << (n % 64)) } else { x });
        }
        for t in [0u32, 1, 4, 6, 7, 10] {
            let got = near_pairs(&values, t, || {});
            let mut brute = Vec::new();
            for i in 0..values.len() {
                for j in i + 1..values.len() {
                    if (values[i] ^ values[j]).count_ones() <= t {
                        brute.push((i as u32, j as u32));
                    }
                }
            }
            assert_eq!(got, brute, "threshold {t}");
        }
    }

    #[test]
    fn stars_take_the_biggest_first() {
        let links = [(1, 2, 3), (1, 3, 1), (4, 3, 2), (5, 6, 0)];
        let got = stars(&links);
        assert_eq!(got[0], (1, vec![(2, 3), (3, 1)]));
        assert_eq!(got[1], (5, vec![(6, 0)]));
        assert_eq!(got.len(), 2);
    }
}
