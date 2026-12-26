"""旧导入入口。现由新版库存管理统一预览、校验和提交表格。"""
from desktop import main


if __name__ == "__main__":
    print("请在「库存管理 → 导入」中选择文件。旧命令不再直接写入账本。")
    main()
