///|
// Positive Int inputs only. Divide before adding to avoid overflow at Int::MAX.
pub fn fill(remaining : Int, threshold : Int) -> Int {
  if remaining < threshold {
    remaining
  } else {
    remaining / 2 + remaining % 2
  }
}
