//! Minimal zero-dependency SHA-256 matching Python `hashlib.sha256` hex digests.

const K: [u32; 64] = [
    0x428a_2f98,
    0x7137_4491,
    0xb5c0_fbcf,
    0xe9b5_dba5,
    0x3956_c25b,
    0x59f1_11f1,
    0x923f_82a4,
    0xab1c_5ed5,
    0xd807_aa98,
    0x1283_5b01,
    0x2431_85be,
    0x550c_7dc3,
    0x72be_5d74,
    0x80de_b1fe,
    0x9bdc_06a7,
    0xc19b_f174,
    0xe49b_69c1,
    0xefbe_4786,
    0x0fc1_9dc6,
    0x240c_a1cc,
    0x2de9_2c6f,
    0x4a74_84aa,
    0x5cb0_a9dc,
    0x76f9_88da,
    0x983e_5152,
    0xa831_c66d,
    0xb003_27c8,
    0xbf59_7fc7,
    0xc6e0_0bf3,
    0xd5a7_9147,
    0x06ca_6351,
    0x1429_2967,
    0x27b7_0a85,
    0x2e1b_2138,
    0x4d2c_6dfc,
    0x5338_0d13,
    0x650a_7354,
    0x766a_0abb,
    0x81c2_c92e,
    0x9272_2c85,
    0xa2bf_e8a1,
    0xa81a_664b,
    0xc24b_8b70,
    0xc76c_51a3,
    0xd192_e819,
    0xd699_0624,
    0xf40e_3585,
    0x106a_a070,
    0x19a4_c116,
    0x1e37_6c08,
    0x2748_774c,
    0x34b0_bcb5,
    0x391c_0cb3,
    0x4ed8_aa4a,
    0x5b9c_ca4f,
    0x682e_6ff3,
    0x748f_82ee,
    0x78a5_636f,
    0x84c8_7814,
    0x8cc7_0208,
    0x90be_fffa,
    0xa450_6ceb,
    0xbef9_a3f7,
    0xc671_78f2,
];

const H0: [u32; 8] = [
    0x6a09_e667,
    0xbb67_ae85,
    0x3c6e_f372,
    0xa54f_f53a,
    0x510e_527f,
    0x9b05_688c,
    0x1f83_d9ab,
    0x5be0_cd19,
];

const HEX: [u8; 16] = *b"0123456789abcdef";

fn compress(state: &mut [u32; 8], block: &[u8; 64]) {
    let mut sched = [0u32; 64];
    for (slot, chunk) in sched.iter_mut().take(16).zip(block.chunks_exact(4)) {
        if let [b0, b1, b2, b3] = *chunk {
            *slot = u32::from_be_bytes([b0, b1, b2, b3]);
        }
    }
    for idx in 16..64 {
        let sig0 = sched[idx - 15].rotate_right(7)
            ^ sched[idx - 15].rotate_right(18)
            ^ (sched[idx - 15] >> 3);
        let sig1 = sched[idx - 2].rotate_right(17)
            ^ sched[idx - 2].rotate_right(19)
            ^ (sched[idx - 2] >> 10);
        sched[idx] = sched[idx - 16]
            .wrapping_add(sig0)
            .wrapping_add(sched[idx - 7])
            .wrapping_add(sig1);
    }
    let [
        mut r0,
        mut r1,
        mut r2,
        mut r3,
        mut r4,
        mut r5,
        mut r6,
        mut r7,
    ] = *state;
    for idx in 0..64 {
        let sum1 = r4.rotate_right(6) ^ r4.rotate_right(11) ^ r4.rotate_right(25);
        let choice = (r4 & r5) ^ ((!r4) & r6);
        let tmp1 = r7
            .wrapping_add(sum1)
            .wrapping_add(choice)
            .wrapping_add(K[idx])
            .wrapping_add(sched[idx]);
        let sum0 = r0.rotate_right(2) ^ r0.rotate_right(13) ^ r0.rotate_right(22);
        let majority = (r0 & r1) ^ (r0 & r2) ^ (r1 & r2);
        let tmp2 = sum0.wrapping_add(majority);
        r7 = r6;
        r6 = r5;
        r5 = r4;
        r4 = r3.wrapping_add(tmp1);
        r3 = r2;
        r2 = r1;
        r1 = r0;
        r0 = tmp1.wrapping_add(tmp2);
    }
    for (slot, delta) in state.iter_mut().zip([r0, r1, r2, r3, r4, r5, r6, r7]) {
        *slot = slot.wrapping_add(delta);
    }
}

/// Compute lowercase hex SHA-256 digest of `bytes`.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut state = H0;
    let bit_len = (bytes.len() as u64).wrapping_mul(8);
    let mut chunks = bytes.chunks_exact(64);
    for chunk in &mut chunks {
        if let Ok(block) = <&[u8; 64]>::try_from(chunk) {
            compress(&mut state, block);
        }
    }
    let rem = chunks.remainder();
    let mut pad = [0u8; 128];
    pad[..rem.len()].copy_from_slice(rem);
    pad[rem.len()] = 0x80;
    let total = if rem.len() < 56 { 64 } else { 128 };
    pad[total - 8..total].copy_from_slice(&bit_len.to_be_bytes());
    for block_slice in pad[..total].chunks_exact(64) {
        if let Ok(block) = <&[u8; 64]>::try_from(block_slice) {
            compress(&mut state, block);
        }
    }
    let mut out = String::with_capacity(64);
    for word in state {
        for byte in word.to_be_bytes() {
            out.push(char::from(HEX[usize::from(byte >> 4)]));
            out.push(char::from(HEX[usize::from(byte & 0x0f)]));
        }
    }
    out
}

/// Return first `n` lowercase hex characters of `sha256(text.as_bytes())`.
pub fn sha256_prefix(text: &str, n: usize) -> String {
    let full = sha256_hex(text.as_bytes());
    full.chars().take(n).collect()
}

#[cfg(test)]
mod tests {
    use super::{sha256_hex, sha256_prefix};

    #[test]
    fn matches_rfc_and_python_hashlib_vectors() {
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(sha256_prefix("default", 24), "37a8eec1ce19687d132fe290");
    }
}
