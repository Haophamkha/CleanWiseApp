from contextlib import contextmanager
import logging

from django.conf import settings
from rest_framework import serializers

from apps.common.cloudinary_storage import delete_uploaded_file, upload_file

logger = logging.getLogger(__name__)
MAX_COMPLAINT_ATTACHMENTS = 5
MAX_COMPLAINT_VIDEOS = 2
IMAGE_TYPES = ('image/jpeg', 'image/png', 'image/webp')
VIDEO_TYPES = ('video/mp4', 'video/quicktime', 'video/webm')


def validate_complaint_media(value):
    mime = value.content_type
    if mime not in IMAGE_TYPES + VIDEO_TYPES:
        raise serializers.ValidationError('Chỉ chấp nhận JPG, PNG, WEBP hoặc video MP4, MOV, WEBM.')
    is_video = mime in VIDEO_TYPES
    if value.size > (50 if is_video else 5) * 1024 * 1024:
        raise serializers.ValidationError('Video tối đa 50MB.' if is_video else 'Ảnh tối đa 5MB.')
    # Check file signatures too; a renamed executable must not pass as video/image.
    header = value.read(32)
    value.seek(0)
    valid = {
        'image/jpeg': header.startswith(b'\xff\xd8\xff'),
        'image/png': header.startswith(b'\x89PNG\r\n\x1a\n'),
        'image/webp': header.startswith(b'RIFF') and header[8:12] == b'WEBP',
        'video/mp4': header[4:8] == b'ftyp',
        'video/quicktime': header[4:8] == b'ftyp' or header[4:8] in (b'moov', b'mdat', b'wide'),
        'video/webm': header.startswith(b'\x1a\x45\xdf\xa3'),
    }[mime]
    if not valid:
        raise serializers.ValidationError('Nội dung tệp không khớp định dạng minh chứng.')
    return value


def validate_attachment_limits(files, existing=()):
    types = [f.content_type for f in files] + [f.file_type for f in existing]
    if sum(t.startswith('image/') for t in types) > MAX_COMPLAINT_ATTACHMENTS:
        raise serializers.ValidationError({'attachments': 'Tối đa 5 ảnh cho một khiếu nại.'})
    if sum(t.startswith('video/') for t in types) > MAX_COMPLAINT_VIDEOS:
        raise serializers.ValidationError({'attachments': 'Tối đa 2 video cho một khiếu nại.'})
    for file in files:
        validate_complaint_media(file)


def validate_complaint_image(value):
    if value.content_type not in ('image/jpeg', 'image/png', 'image/webp'):
        raise serializers.ValidationError('Chỉ chấp nhận file ảnh (jpeg/png/webp).')
    if value.size > 5 * 1024 * 1024:
        raise serializers.ValidationError('Ảnh tối đa 5MB.')
    return value


@contextmanager
def uploaded_complaint_images(files, *, public_id_prefix='complaint'):
    uploads = []
    try:
        for file in files:
            resource_type = 'video' if file.content_type in VIDEO_TYPES else 'image'
            uploaded = upload_file(
                file, folder=settings.CLOUDINARY_COMPLAINT_IMAGE_FOLDER,
                public_id_prefix=public_id_prefix, field_name='attachments',
                resource_type=resource_type,
            )
            uploads.append({
                'file': uploaded['url'],
                'public_id': uploaded['public_id'],
                'file_type': file.content_type,
                '_resource_type': resource_type,
            })
        yield [{k: v for k, v in item.items() if k != '_resource_type'} for item in uploads]
    except Exception:
        for upload in uploads:
            try:
                delete_uploaded_file(upload['public_id'], resource_type=upload['_resource_type'])
            except Exception:
                logger.warning('Could not remove failed complaint evidence upload', exc_info=True)
        raise
