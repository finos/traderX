// State 009 automatic fills, after order and price eligibility checks.
fn fill_quantity(remaining: u32, threshold: u32) -> u32 {
    if remaining < threshold {
        remaining
    } else {
        remaining.div_ceil(2)
    }
}

#[cfg(not(kani))]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use std::io::{self, BufRead, Write};

    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let line = line?;
        let (remaining, threshold) = line.split_once(' ').ok_or("expected remaining threshold")?;
        let fill = fill_quantity(remaining.parse()?, threshold.parse()?);
        writeln!(out, "{fill}")?;
    }
    out.flush()?;
    Ok(())
}

#[test]
fn boundaries() {
    assert_eq!(fill_quantity(999, 1000), 999);
    assert_eq!(fill_quantity(1000, 1000), 500);
    assert_eq!(fill_quantity(1001, 1000), 501);
    assert_eq!(fill_quantity(5, 5), 3);
    assert_eq!(fill_quantity(i32::MAX as u32, 1), 1_073_741_824);
}

#[cfg(kani)]
#[kani::proof]
fn exact_fill_policy() {
    let remaining: u32 = kani::any();
    let threshold: u32 = kani::any();
    let domain = 1..=i32::MAX as u32;
    kani::assume(domain.contains(&remaining) && domain.contains(&threshold));

    let fill = fill_quantity(remaining, threshold);
    assert!(fill >= 1 && fill <= remaining);
    let after = remaining - fill;
    assert_eq!(after + fill, remaining);

    if remaining < threshold {
        assert_eq!(after, 0);
    } else {
        // The larger half is either equal to the smaller half or one greater.
        assert!(fill == after || fill == after + 1);
    }
}
