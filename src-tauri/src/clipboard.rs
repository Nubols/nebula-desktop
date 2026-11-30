use serde::Serialize;

#[derive(Serialize)]
pub struct ClipboardImage {
    width: u32,
    height: u32,
    rgba: Vec<u8>,
}

#[cfg(target_os = "linux")]
fn rgba_pixels(
    pixels: &[u8],
    width: usize,
    height: usize,
    stride: usize,
    channels: usize,
) -> Result<Vec<u8>, String> {
    if width == 0
        || height == 0
        || width
            .checked_mul(height)
            .map_or(true, |n| n > 16 * 1024 * 1024)
    {
        return Err("Clipboard image dimensions exceed the supported limit".into());
    }
    if !matches!(channels, 3 | 4) || stride < width * channels {
        return Err("Clipboard image has an unsupported pixel layout".into());
    }
    let required = (height - 1)
        .checked_mul(stride)
        .and_then(|n| n.checked_add(width * channels))
        .ok_or("Clipboard image size overflow")?;
    if pixels.len() < required {
        return Err("Clipboard image pixel data is incomplete".into());
    }
    let mut rgba = Vec::with_capacity(width * height * 4);
    for row in 0..height {
        for pixel in pixels[row * stride..row * stride + width * channels].chunks_exact(channels) {
            rgba.extend_from_slice(&pixel[..3]);
            rgba.push(if channels == 4 { pixel[3] } else { 255 });
        }
    }
    Ok(rgba)
}

/// Use the focused application's GTK clipboard rather than a privileged
/// Wayland data-control protocol or an unrelated X11 display connection.
#[cfg(target_os = "linux")]
#[tauri::command]
pub async fn read_clipboard_image(
    window: tauri::WebviewWindow,
) -> Result<Option<ClipboardImage>, String> {
    use gtk::prelude::*;
    let (sender, receiver) = std::sync::mpsc::sync_channel(1);
    let target = window.clone();
    window
        .run_on_main_thread(move || {
            let native = match target.gtk_window() {
                Ok(window) => window,
                Err(error) => {
                    let _ = sender.send(Err(error.to_string()));
                    return;
                }
            };
            native
                .clipboard(&gtk::gdk::SELECTION_CLIPBOARD)
                .request_image(move |_, image| {
                    let result = image
                        .map(|image| {
                            if image.bits_per_sample() != 8
                                || image.width() <= 0
                                || image.height() <= 0
                                || image.rowstride() <= 0
                            {
                                return Err("Clipboard image has an unsupported format".into());
                            }
                            let bytes = image.read_pixel_bytes();
                            let width = image.width() as usize;
                            let height = image.height() as usize;
                            let rgba = rgba_pixels(
                                bytes.as_ref(),
                                width,
                                height,
                                image.rowstride() as usize,
                                image.n_channels() as usize,
                            )?;
                            Ok(ClipboardImage {
                                width: width as u32,
                                height: height as u32,
                                rgba,
                            })
                        })
                        .transpose();
                    let _ = sender.send(result);
                });
        })
        .map_err(|error| error.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        receiver.recv_timeout(std::time::Duration::from_secs(5))
    })
    .await
    .map_err(|error| error.to_string())?
    .map_err(|_| "Clipboard image request timed out".to_string())?
}

#[cfg(not(target_os = "linux"))]
#[tauri::command]
pub async fn read_clipboard_image(
    _window: tauri::WebviewWindow,
) -> Result<Option<ClipboardImage>, String> {
    Ok(None)
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::rgba_pixels;

    #[test]
    fn padded_rgb_rows_preserve_pixels_without_reading_padding() {
        let pixels = [1, 2, 3, 90, 4, 5, 6];
        assert_eq!(
            rgba_pixels(&pixels, 1, 2, 4, 3).unwrap(),
            [1, 2, 3, 255, 4, 5, 6, 255]
        );
    }

    #[test]
    fn rgba_preserves_alpha() {
        assert_eq!(
            rgba_pixels(&[10, 20, 30, 40], 1, 1, 4, 4).unwrap(),
            [10, 20, 30, 40]
        );
    }

    #[test]
    fn malformed_or_oversized_buffers_are_rejected() {
        assert!(rgba_pixels(&[1, 2], 1, 1, 3, 3).is_err());
        assert!(rgba_pixels(&[1, 2, 3], 1, 1, 2, 3).is_err());
        assert!(rgba_pixels(&[], 0, 1, 0, 3).is_err());
        assert!(rgba_pixels(&[], usize::MAX, 2, 0, 4).is_err());
    }
}
