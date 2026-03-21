"""TCP Platform - File Upload Security Utilities.

Validates file uploads by extension AND magic bytes (MIME type),
prevents path traversal, enforces size limits, and sanitizes filenames.
"""
import os
import uuid
import mimetypes
from werkzeug.utils import secure_filename

# Extension → allowed MIME types mapping
ALLOWED_FILES = {
    'pdf':  ['application/pdf'],
    'doc':  ['application/msword'],
    'docx': ['application/vnd.openxmlformats-officedocument.wordprocessingml.document'],
    'ppt':  ['application/vnd.ms-powerpoint'],
    'pptx': ['application/vnd.openxmlformats-officedocument.presentationml.presentation'],
    'txt':  ['text/plain'],
    'md':   ['text/plain', 'text/markdown'],
    'png':  ['image/png'],
    'jpg':  ['image/jpeg'],
    'jpeg': ['image/jpeg'],
    'gif':  ['image/gif'],
    'zip':  ['application/zip', 'application/x-zip-compressed'],
}

# Magic bytes for common file types (first N bytes)
MAGIC_BYTES = {
    'pdf':  [b'%PDF'],
    'png':  [b'\x89PNG'],
    'jpg':  [b'\xff\xd8\xff'],
    'jpeg': [b'\xff\xd8\xff'],
    'gif':  [b'GIF87a', b'GIF89a'],
    'zip':  [b'PK\x03\x04', b'PK\x05\x06'],
    'docx': [b'PK\x03\x04'],  # OOXML is ZIP-based
    'pptx': [b'PK\x03\x04'],
}

MAX_FILENAME_LENGTH = 200


def allowed_extension(filename):
    """Check if the file extension is in the allowed list."""
    if '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_FILES


def validate_file_content(file_storage):
    """Validate file content against magic bytes.

    Args:
        file_storage: Werkzeug FileStorage object

    Returns:
        tuple: (is_valid: bool, message: str)
    """
    if not file_storage or not file_storage.filename:
        return False, 'No file provided.'

    filename = file_storage.filename
    if not allowed_extension(filename):
        return False, f'File type not allowed. Allowed: {", ".join(sorted(ALLOWED_FILES.keys()))}'

    ext = filename.rsplit('.', 1)[1].lower()

    # Read first 16 bytes for magic byte check
    header = file_storage.read(16)
    file_storage.seek(0)  # Reset file position

    if len(header) == 0:
        return False, 'File is empty.'

    # Check magic bytes if we have a signature for this type
    if ext in MAGIC_BYTES:
        signatures = MAGIC_BYTES[ext]
        matched = any(header.startswith(sig) for sig in signatures)
        if not matched:
            return False, f'File content does not match .{ext} format. Possible file type spoofing.'

    return True, 'Valid'


def safe_save_file(file_storage, upload_dir, subfolder=''):
    """Securely save an uploaded file.

    Args:
        file_storage: Werkzeug FileStorage object
        upload_dir: Base upload directory
        subfolder: Optional subfolder (e.g., 'contributions', 'avatars')

    Returns:
        tuple: (saved_path: str, original_name: str) or (None, error_message)
    """
    is_valid, message = validate_file_content(file_storage)
    if not is_valid:
        return None, message

    # Sanitize filename and add UUID prefix to prevent collisions
    original_name = secure_filename(file_storage.filename)
    if len(original_name) > MAX_FILENAME_LENGTH:
        ext = original_name.rsplit('.', 1)[1] if '.' in original_name else ''
        original_name = original_name[:MAX_FILENAME_LENGTH - len(ext) - 1] + '.' + ext

    unique_name = f"{uuid.uuid4().hex}_{original_name}"

    # Build save path (prevent traversal)
    if subfolder:
        subfolder = secure_filename(subfolder)
    save_dir = os.path.join(upload_dir, subfolder) if subfolder else upload_dir
    os.makedirs(save_dir, exist_ok=True)

    filepath = os.path.join(save_dir, unique_name)

    # Verify the resolved path is within upload_dir (prevent traversal attacks)
    real_upload = os.path.realpath(upload_dir)
    real_filepath = os.path.realpath(filepath)
    if not real_filepath.startswith(real_upload):
        return None, 'Invalid file path detected.'

    file_storage.save(filepath)
    return filepath, original_name


def get_file_size_mb(file_storage):
    """Get file size in MB without consuming the stream."""
    file_storage.seek(0, os.SEEK_END)
    size = file_storage.tell()
    file_storage.seek(0)
    return size / (1024 * 1024)
