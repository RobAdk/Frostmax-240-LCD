#!/usr/bin/env python3
"""Static disassembly helper for LcdComm.dll (reference/analysis only; never executes the DLL).

Usage:
  disasm.py DLL                       -> list exports
  disasm.py DLL ADDR_OR_EXPORT [N]    -> disassemble a function (stops at ret/int3, max N insns)
  disasm.py DLL --data ADDR LEN       -> hex dump bytes at a virtual address
Calls to Windows APIs are labelled with their names; calls to internal
functions are listed at the end so you can disassemble them next.
"""
import sys
import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

pe = pefile.PE(sys.argv[1])
base = pe.OPTIONAL_HEADER.ImageBase

# Map IAT slot address -> "DLL!Function" so "call qword ptr [rip+X]" can be named.
iat = {}
for entry in pe.DIRECTORY_ENTRY_IMPORT:
    for imp in entry.imports:
        if imp.name:
            iat[imp.address] = imp.name.decode()
exports = {base + s.address: s.name.decode() for s in pe.DIRECTORY_ENTRY_EXPORT.symbols}
by_name = {v: k for k, v in exports.items()}


def read(va, n):
    return pe.get_data(va - base, n)


def disasm(va, limit=400):
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = False
    code = read(va, limit * 15)
    callees = set()
    for n, ins in enumerate(md.disasm(code, va)):
        note = ""
        # RIP-relative memory operand -> compute absolute target for readability
        if "rip" in ins.op_str and "[rip" in ins.op_str:
            try:
                disp = int(ins.op_str.split("[rip")[1].split("]")[0].replace(" ", ""), 16)
                tgt = ins.address + ins.size + disp
                note = f"  ; -> 0x{tgt:x}" + (f" {iat[tgt]}" if tgt in iat else "")
            except ValueError:
                pass
        if ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
            tgt = int(ins.op_str, 16)
            if ins.mnemonic == "call":
                callees.add(tgt)
            if tgt in exports:
                note = f"  ; {exports[tgt]}"
        print(f"  {ins.address:x}: {ins.mnemonic:6} {ins.op_str}{note}")
        if ins.mnemonic in ("ret", "int3") or n >= limit:
            break
    if callees:
        print("internal calls:", ", ".join(f"0x{c:x}" + (f"({exports[c]})" if c in exports else "") for c in sorted(callees)))


if len(sys.argv) == 2:
    for a, nme in sorted(exports.items()):
        print(f"0x{a:x} {nme}")
elif sys.argv[2] == "--data":
    va, n = int(sys.argv[3], 16), int(sys.argv[4])
    data = read(va, n)
    for i in range(0, n, 16):
        chunk = data[i:i + 16]
        print(f"{va+i:x}: {chunk.hex(' '):48} {''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)}")
else:
    a = sys.argv[2]
    va = by_name[a] if a in by_name else int(a, 16)
    disasm(va, int(sys.argv[3]) if len(sys.argv) > 3 else 400)
