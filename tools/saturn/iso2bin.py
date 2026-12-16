"""A 2048-byte-sector ISO to a raw MODE1/2352 .bin and its .cue, for ODEs such as the Satiator that want
bin/cue: each sector gets its sync, header (its address, mode 1), the data, EDC and the ECC (P and Q
parity, as a pressed disc has them).

    python tools/saturn/iso2bin.py build/saturn/level.iso      -> build/saturn/sat/level.bin, level.cue
"""
import os
import sys

# the EDC (CRC-32 of CD-ROM, poly 0xD8018001 reflected) and the ECC's GF(2^8) tables
EDC = []
for i in range(256):
    e = i
    for _ in range(8):
        e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
    EDC.append(e)
F, B = [0] * 256, [0] * 256
for i in range(256):
    j = (i << 1) ^ (0x11D if i & 0x80 else 0)
    F[i] = j & 0xFF
    B[i ^ j & 0xFF] = i
SYNC = bytes([0] + [0xFF] * 10 + [0])


def edc(buf):
    e = 0
    for b in buf:
        e = (e >> 8) ^ EDC[(e ^ b) & 0xFF]
    return e


def ecc_part(s, major, minor, mmult, minc, out_off):
    """P (86 x 24) or Q (52 x 43) parity over bytes 12.. of the sector (in place)"""
    size = major * minor
    for mj in range(major):
        idx = (mj >> 1) * mmult + (mj & 1)
        a = b = 0
        for _ in range(minor):
            t = s[12 + idx]
            idx += minc
            if idx >= size:
                idx -= size
            a ^= t
            b ^= t
            a = F[a]
        a = B[F[a] ^ b]
        s[out_off + mj] = a
        s[out_off + mj + major] = a ^ b


def sector(lba, data):
    s = bytearray(2352)
    s[0:12] = SYNC
    a = lba + 150
    m, sec, f = a // 4500, a // 75 % 60, a % 75
    bcd = lambda v: (v // 10) << 4 | v % 10
    s[12:16] = bytes([bcd(m), bcd(sec), bcd(f), 1])
    s[16:2064] = data
    s[2064:2068] = edc(s[0:2064]).to_bytes(4, "little")
    ecc_part(s, 86, 24, 2, 86, 2076)
    ecc_part(s, 52, 43, 86, 88, 2248)
    return bytes(s)


def main():
    iso = sys.argv[1]
    name = os.path.splitext(os.path.basename(iso))[0]
    out = os.path.join(os.path.dirname(iso), "sat")
    os.makedirs(out, exist_ok=True)
    raw = open(iso, "rb").read()
    assert len(raw) % 2048 == 0
    with open(os.path.join(out, name + ".bin"), "wb") as f:
        for i in range(len(raw) // 2048):
            f.write(sector(i, raw[i * 2048:(i + 1) * 2048]))
    open(os.path.join(out, name + ".cue"), "w", newline="\r\n").write(
        f'FILE "{name}.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    print(f"{name}: {len(raw) // 2048} sectors -> {out}{os.sep}{name}.bin, .cue")


if __name__ == "__main__":
    main()
