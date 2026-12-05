pub fn greet(n: &str) -> String { format!("hello, {n}") }
#[cfg(test)]
mod tests { #[test] fn t() { assert_eq!(super::greet("x"), "hello, x"); } }
