# tests/data/test_loader.py
"""测试数据加载与注释剥离。"""
import os
from src.data.loader import DataLoader

def test_jsonc_comment_stripping(tmp_path):
    # 创建一个临时的 JSONC 文件
    jsonc_content = """
    {
        "system": { // 系统级
            "year": 2030,
            "periods": 24
        }
    }
    """
    file_path = tmp_path / "test.jsonc"
    file_path.write_text(jsonc_content)
    
    loader = DataLoader(str(file_path), is_local_dev=True)
    data = loader.load()
    
    assert data["system"]["year"] == 2030
    assert data["system"]["periods"] == 24
