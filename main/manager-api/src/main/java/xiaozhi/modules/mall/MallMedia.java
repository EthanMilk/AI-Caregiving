package xiaozhi.modules.mall;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.FileSystemResource;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import xiaozhi.common.utils.Result;

import java.io.*;
import java.nio.file.*;
import java.util.*;

import javax.imageio.*;

@RestController
public class MallMedia {
    final MallStore s;
    final Path directory;

    public MallMedia(MallStore s, @Value("${mall.media-dir:data/mall/media}") String directory) {
        this.s = s;
        this.directory = Path.of(directory).toAbsolutePath().normalize();
    }

    @PostMapping("/mall/admin/media")
    public Result<Object> upload(@RequestParam("file") MultipartFile file) throws IOException {
        long u = MallStore.user();
        s.allow(u, "GOODS", "CONTENT");
        if (file.getSize() > 5 * 1024 * 1024) throw MallStore.problem("图片不能超过 5 MB");
        try (var stream = ImageIO.createImageInputStream(file.getInputStream())) {
            var iter = ImageIO.getImageReaders(stream);
            if (!iter.hasNext()) throw MallStore.problem("请选择 PNG 或 JPEG 图片");
            var reader = iter.next();
            try {
                reader.setInput(stream, true, true);
                int width = reader.getWidth(0), height = reader.getHeight(0);
                String fmt = reader.getFormatName().toLowerCase(Locale.ROOT);
                if (!Set.of("jpeg", "jpg", "png").contains(fmt)
                        || (long) width * height > 12000000L)
                    throw MallStore.problem("图片格式或分辨率不支持");
                String name = MallStore.id() + (fmt.equals("png") ? ".png" : ".jpg");
                Files.createDirectories(directory);
                var pic = reader.read(0);
                try (var out =
                        Files.newOutputStream(
                                directory.resolve(name), StandardOpenOption.CREATE_NEW)) {
                    ImageIO.write(pic, fmt, out);
                }
                s.audit(u, "MEDIA_UPLOAD", name, "上传商品或活动图片");
                return MallController.ok("/mall-ui/media/" + name);
            } finally {
                reader.dispose();
            }
        }
    }

    @GetMapping("/mall-ui/media/{name}")
    public ResponseEntity<FileSystemResource> image(@PathVariable String name) {
        if (!name.matches("[0-9a-f]{32}\\.(png|jpg)")) return ResponseEntity.notFound().build();
        var f = new FileSystemResource(directory.resolve(name));
        if (!f.isReadable()) return ResponseEntity.notFound().build();
        return ResponseEntity.ok()
                .contentType(name.endsWith(".png") ? MediaType.IMAGE_PNG : MediaType.IMAGE_JPEG)
                .header("X-Content-Type-Options", "nosniff")
                .body(f);
    }
}
