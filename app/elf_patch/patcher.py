import json
import struct

import argparse

from app.parser import tools

class TranslationHeader:
    STRUCT_FORMAT = "<I"  # Little-endian, 1 unsigned int (u32)

    def __init__(self, num: int):
        self.num = num

    @classmethod
    def from_bytes(cls, data: bytes):
        num, = struct.unpack(cls.STRUCT_FORMAT, data[:4])
        return cls(num)

    def to_bytes(self) -> bytes:
        return struct.pack(self.STRUCT_FORMAT, self.num)


class TranslationEntry:
    HEADER_FORMAT = "<IH"  # Little-endian: u32 offset, u16 size, followed by size bytes
    HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
    MAX_BUFFER_SIZE = 1024

    def __init__(self, offset: int, size: int, buffer: bytes):
        if size < 0 or size > self.MAX_BUFFER_SIZE:
            raise ValueError(f"Entry size out of range (0..{self.MAX_BUFFER_SIZE}): {size}")
        if len(buffer) != size:
            raise ValueError(f"Entry buffer length {len(buffer)} != size {size}")
        self.offset = offset
        self.size = size
        self.buffer = bytes(buffer)

    @classmethod
    def from_bytes(cls, data: bytes, pos: int = 0) -> tuple["TranslationEntry", int]:
        if pos + cls.HEADER_SIZE > len(data):
            raise ValueError("Truncated EBTRANS entry header")
        offset, size = struct.unpack_from(cls.HEADER_FORMAT, data, pos)
        end = pos + cls.HEADER_SIZE + size
        if end > len(data):
            raise ValueError("Truncated EBTRANS entry payload")
        return cls(offset, size, data[pos + cls.HEADER_SIZE : end]), end

    def to_bytes(self) -> bytes:
        return struct.pack(self.HEADER_FORMAT, self.offset, self.size) + self.buffer


class Patcher:
    def __init__(self):
        self.data = None

    # Load Translation downloaded from Crowdin.
    def load_translation(self, path: str):
        """加载翻译数据，支持单个文件或目录（自动合并所有 chunk_*.json）"""
        import glob
        import os

        if os.path.isfile(path):
            # 单个文件
            with open(path, "r", encoding="utf-8") as json_file:
                self.data = json.load(json_file)
        elif os.path.isdir(path):
            # 目录：合并所有 chunk_*.json 文件
            pattern = os.path.join(path, "chunk_*.json")
            chunk_files = sorted(glob.glob(pattern))

            if not chunk_files:
                raise ValueError(f"No chunk_*.json files found in directory: {path}")

            print(f"Found {len(chunk_files)} chunk files, merging...")
            self.data = []
            for chunk_file in chunk_files:
                with open(chunk_file, "r", encoding="utf-8") as json_file:
                    chunk_data = json.load(json_file)
                    self.data.extend(chunk_data)
                    print(f"  Loaded {os.path.basename(chunk_file)}: {len(chunk_data)} entries")
            print(f"Total entries loaded: {len(self.data)}")
        else:
            raise ValueError(f"Path does not exist: {path}")

    @staticmethod
    def extract_technical(technical: str) -> tuple[str, str, int]:
        # elf:data:0x0025089C,ram:0x08A5489C,size:24
        parts = technical.split(",")
        elf_data = parts[0].split(":")[2]  # 0x0025089C
        ram_data = parts[1].split(":")[1]  # 0x08A5489C
        size = int(parts[2].split(":")[1].split("\n")[0])  # 24

        # print("elf_data:", elf_data)
        # print("ram_data:", ram_data)
        # print("size:", size)
        return (elf_data, ram_data, size)

    @staticmethod
    def process_escape_sequences(text: str) -> bytes:
        """处理包含 \\xHH 转义序列的文本，转换为字节"""
        result = bytearray()
        i = 0
        
        while i < len(text):
            # 查找 \xHH 模式
            if i + 3 < len(text) and text[i:i+2] == '\\x':
                try:
                    # 尝试解析十六进制字节
                    hex_str = text[i+2:i+4]
                    byte_value = int(hex_str, 16)
                    result.append(byte_value)
                    i += 4
                    continue
                except (ValueError, IndexError):
                    # 不是有效的十六进制，当作普通文本处理
                    pass
            
            # 普通字符，累积直到遇到下一个转义序列
            j = i
            while j < len(text):
                if j + 3 < len(text) and text[j:j+2] == '\\x':
                    break
                j += 1
            
            # 将这段普通文本转换为 EVA SJIS
            if j > i:
                segment = text[i:j]
                segment_bytes = tools.to_eva_sjis(segment)
                result.extend(segment_bytes)
                i = j
            else:
                # 单个无法识别的字符
                result.extend(tools.to_eva_sjis(text[i]))
                i += 1
        
        return bytes(result)

    def patch_translation(self) -> list:
        entries = []
        
        # 首先按照地址排序所有条目
        sorted_data = sorted(self.data, key=lambda x: int(self.extract_technical(x["context"])[0], 16))
        
        for i, elem in enumerate(sorted_data):
            """
            {
                "key": "elf:rodata:0x001D144C,ram:0x089D544C,size:20",
                "original": "●戦闘デモテスト",
                "translation": "战斗演示试验",
                "stage": 1,
                "context": "elf:rodata:0x001D144C,ram:0x089D544C,size:20\n106"
            },
            """
            elf_vmaddr, ram_vmaddr, size = self.extract_technical(elem["context"])
            current_offset = int(elf_vmaddr, 16)
            
            print(elem["translation"])
            original_bytes = tools.to_eva_sjis(elem["original"])
            
            # 处理可能包含转义序列的翻译文本
            translation_text = elem["translation"]
            if '\\x' in translation_text:
                translation_bytes = self.process_escape_sequences(translation_text)
            else:
                translation_bytes = tools.to_eva_sjis(translation_text)
            
            # 计算翻译文本需要的空间（包括结尾的 \0）
            required_space = len(translation_bytes) + 1
            
            # 计算可用空间：如果有下一个条目，用下一个地址减去当前地址；否则使用原始 size
            if i + 1 < len(sorted_data):
                next_elf_vmaddr, _, _ = self.extract_technical(sorted_data[i + 1]["context"])
                next_offset = int(next_elf_vmaddr, 16)
                available_space = next_offset - current_offset
            else:
                available_space = size
            
            # 检查空间是否足够（仅在翻译比原文长时才报错）
            if required_space > available_space and len(translation_bytes) > len(original_bytes):
                print(f"Failed: {elem['translation']} (需要 {required_space} 字节，可用 {available_space} 字节)，原文：{len(original_bytes) + 1}字节")
                continue
            if len(translation_bytes) > 1023:
                print(f"Failed: {elem['translation']} (翻译文本超过 1023 字节限制)")
                continue
            
            if len(translation_bytes) == len(original_bytes):
                hex = translation_bytes.hex()
                print(f"Equal length: {elem['translation']} ({len(translation_bytes)} bytes)")
            else:
                hex = translation_bytes.hex() + b"\x00".hex()
                print(f"Adjusted length: {elem['translation']} ({len(translation_bytes)+1} bytes with null terminator), Original: {len(original_bytes)} bytes")
                
            buffer = bytes.fromhex(hex)
            
            entry = TranslationEntry(
                offset=int(ram_vmaddr, 16),
                size=len(buffer),
                buffer=buffer
            )

            entries.append(entry)
        return entries

    def patch(self, eboot_filepath: str):
        self.patch_translation(eboot_filepath)


if __name__ == "__main__":
  
    import sys
    import os
    parser = argparse.ArgumentParser(
        prog="ELF Patcher", description="Patch ELF Encoding Table and SJIS Strings"
    )

    parser.add_argument("-t", "--translation_path", required=True, help="Path to translation JSON file or directory containing chunk_*.json files")
    parser.add_argument("-o", help="Output file path", default="EBTRANS.BIN")
    args = parser.parse_args()

    # 检查 translation_path 是否存在
    if not os.path.exists(args.translation_path):
        print(f"Error: Translation path '{args.translation_path}' does not exist.", file=sys.stderr)
        sys.exit(1)

    # 检查输出路径是否可写
    out_dir = os.path.dirname(args.o) or '.'
    if not os.access(out_dir, os.W_OK):
        print(f"Error: Output directory '{out_dir}' is not writable.", file=sys.stderr)
        sys.exit(1)

    patcher = Patcher()
    try:
        patcher.load_translation(args.translation_path)
    except Exception as e:
        print(f"Error loading translation file: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        entries = patcher.patch_translation()
    except Exception as e:
        print(f"Error processing translation entries: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Success: {len(entries)}")

    header = TranslationHeader(num=len(entries))
    try:
        with open(args.o, "wb") as f:
            f.write(header.to_bytes())
            for entry in entries:
                f.write(entry.to_bytes())
    except Exception as e:
        print(f"Error writing output file: {e}", file=sys.stderr)
        sys.exit(1)