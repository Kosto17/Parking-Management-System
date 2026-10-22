import struct
import zlib
import os

def create_png(width, height, file_path):
    # Generates a solid rounded icon with a 'P' letter representation
    raw_data = bytearray()
    
    bg_r, bg_g, bg_b = 37, 99, 235 # Royal blue (#2563eb)
    accent_r, accent_g, accent_b = 255, 255, 255 # White

    cx, cy = width / 2, height / 2
    r_outer = width * 0.45

    for y in range(height):
        raw_data.append(0) # Filter byte: None
        for x in range(width):
            dx = x - cx
            dy = y - cy
            dist = (dx*dx + dy*dy) ** 0.5

            if dist > r_outer:
                # Outside circle
                raw_data.extend([15, 23, 42, 0]) # Transparent / Slate 900
            else:
                # Inside circle
                # Draw letter 'P' shape
                px = (x - cx) / width
                py = (y - cy) / height
                
                is_p = False
                # Vertical stem
                if -0.20 <= px <= -0.10 and -0.28 <= py <= 0.28:
                    is_p = True
                # Top horizontal bar
                elif -0.20 <= px <= 0.12 and -0.28 <= py <= -0.18:
                    is_p = True
                # Middle horizontal bar
                elif -0.20 <= px <= 0.12 and -0.05 <= py <= 0.05:
                    is_p = True
                # Right curved loop
                elif 0.02 <= px <= 0.18 and -0.28 <= py <= 0.05:
                    if not (-0.10 <= px <= 0.08 and -0.18 <= py <= -0.05):
                        is_p = True

                if is_p:
                    raw_data.extend([accent_r, accent_g, accent_b, 255])
                else:
                    # Subtle gradient
                    gradient_val = int(bg_b - (y / height) * 40)
                    raw_data.extend([bg_r, bg_g, max(0, gradient_val), 255])

    # PNG Signature
    png = bytearray(b'\x89PNG\r\n\x1a\n')

    # IHDR Chunk
    ihdr_data = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    ihdr_crc = zlib.crc32(b'IHDR' + ihdr_data)
    png.extend(struct.pack('>I', len(ihdr_data)))
    png.extend(b'IHDR')
    png.extend(ihdr_data)
    png.extend(struct.pack('>I', ihdr_crc))

    # IDAT Chunk
    compressed_data = zlib.compress(raw_data, level=9)
    idat_crc = zlib.crc32(b'IDAT' + compressed_data)
    png.extend(struct.pack('>I', len(compressed_data)))
    png.extend(b'IDAT')
    png.extend(compressed_data)
    png.extend(struct.pack('>I', idat_crc))

    # IEND Chunk
    iend_crc = zlib.crc32(b'IEND')
    png.extend(struct.pack('>I', 0))
    png.extend(b'IEND')
    png.extend(struct.pack('>I', iend_crc))

    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'wb') as f:
        f.write(png)
    print(f"Generated {file_path}")

create_png(192, 192, r'C:\Users\dell\.gemini\antigravity\scratch\parking-system\static\icons\icon-192.png')
create_png(512, 512, r'C:\Users\dell\.gemini\antigravity\scratch\parking-system\static\icons\icon-512.png')
