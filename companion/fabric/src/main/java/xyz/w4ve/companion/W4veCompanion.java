package xyz.w4ve.companion;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.CompletableFuture;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.context.CommandContext;
import com.mojang.brigadier.suggestion.Suggestions;
import com.mojang.brigadier.suggestion.SuggestionsBuilder;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerPlayer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import xyz.w4ve.companion.mixin.CommandSourceStackAccessor;

/**
 * {@code /stats ...} is the same as typing {@code !!stats ...} in chat, without the chat.
 *
 * <p>MCDR and the W4VE guardian both read chat from the server log: a line
 * {@code [12:00:00] [Server thread/INFO]: <Player> !!stats rank used water_bucket}. A slash
 * command never reaches the log as chat, so this mod writes that line for the player. On a
 * Fabric server a mod's log line carries no logger name, so it is indistinguishable from the
 * player typing it, which is the point: nothing changes on the MCDR side.
 *
 * <p>It only ever writes the name of the player who typed the command. {@code /execute as Hugo
 * run stats} and command blocks are refused, so an op cannot speak in someone else's name to a
 * plugin that checks permissions by name. Nothing else is decided here: who may do what stays
 * with MCDR or the guardian.
 *
 * <p>Which commands exist is in {@code config/w4ve-companion.json}:
 * {@code {"commands": {"stats": "!!stats"}}}. A name that already exists (vanilla or another
 * mod) is left alone.
 */
public final class W4veCompanion implements ModInitializer {

    static final Logger LOG = LoggerFactory.getLogger("w4ve-companion");
    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();

    private static final List<String> W4VE_FIRST = List.of("status", "plugin", "permission", "refresh", "reload");
    private static final List<String> W4VE_PLUGIN = List.of("list", "reload", "load", "unload", "enable", "disable");
    private static final List<String> W4VE_PERMISSION = List.of("list", "set", "remove");
    private static final List<String> LEVELS = List.of("guest", "user", "helper", "admin", "owner");

    private static final List<String> STATS_FIRST = List.of("query", "rank", "scoreboard", "list", "save", "del", "add_player");
    private static final List<String> STAT_CLASSES = List.of(
            "used", "mined", "broken", "crafted", "picked_up", "dropped", "killed", "killed_by", "custom");

    @Override
    public void onInitialize() {
        Map<String, String> commands = readConfig(FabricLoader.getInstance().getConfigDir().resolve("w4ve-companion.json"));
        CommandRegistrationCallback.EVENT.register((dispatcher, registryAccess, environment) -> {
            for (Map.Entry<String, String> e : commands.entrySet()) {
                String name = e.getKey();
                String prefix = e.getValue();
                if (dispatcher.getRoot().getChild(name) != null) {
                    LOG.warn("/{} already exists, so it stays as it is (not {})", name, prefix);
                    continue;
                }
                dispatcher.register(Commands.literal(name)
                        .executes(c -> run(c, prefix, ""))
                        .then(Commands.argument("args", StringArgumentType.greedyString())
                                .suggests((c, b) -> suggest(prefix, c, b))
                                .executes(c -> run(c, prefix, StringArgumentType.getString(c, "args")))));
            }
            LOG.info("slash commands: {}", commands);
        });
    }

    // ------------------------------------------------------------------ config

    static Map<String, String> readConfig(Path file) {
        Map<String, String> out = new LinkedHashMap<>();
        try {
            if (!Files.exists(file)) {
                JsonObject cmds = new JsonObject();
                cmds.addProperty("w4ve", "!!w4ve");
                JsonObject root = new JsonObject();
                root.add("commands", cmds);
                Files.createDirectories(file.getParent());
                Files.writeString(file, GSON.toJson(root) + "\n", StandardCharsets.UTF_8);
            }
            JsonObject root = GSON.fromJson(Files.readString(file, StandardCharsets.UTF_8), JsonObject.class);
            JsonObject cmds = root == null ? null : root.getAsJsonObject("commands");
            if (cmds == null) {
                LOG.warn("{} has no \"commands\": no slash commands", file);
                return out;
            }
            for (Map.Entry<String, JsonElement> e : cmds.entrySet()) {
                String name = e.getKey();
                String prefix = e.getValue().isJsonPrimitive() ? e.getValue().getAsString().trim() : "";
                if (!name.matches("[a-z0-9_\\-]{1,32}") || !prefix.matches("!![A-Za-z0-9_\\-]+")) {
                    LOG.warn("{}: \"{}\": \"{}\" skipped (a lower case name and a !!command)", file, name, prefix);
                    continue;
                }
                out.put(name, prefix);
            }
        } catch (IOException | RuntimeException ex) {
            LOG.error("could not read {}: {}", file, ex.toString());
        }
        return out;
    }

    // ------------------------------------------------------------------ running

    private static int run(CommandContext<CommandSourceStack> c, String prefix, String args) {
        CommandSourceStack src = c.getSource();
        // Chat cannot carry line breaks, but a function file could: one line, always, or the
        // rest would be read as server output.
        String line = (prefix + (args.isBlank() ? "" : " " + args.trim())).replaceAll("[\\r\\n]+", " ");
        ServerPlayer player = src.getPlayer();
        if (player == null || ((CommandSourceStackAccessor) (Object) src).w4ve$source() != player) {
            src.sendFailure(Component.literal(player == null
                    ? "From the console, type " + line + " directly."
                    : "Only the player can run this, typed by themselves."));
            return 0;
        }
        LOG.info("<{}> {}", player.getGameProfile().getName(), line);
        return 1;
    }

    // ------------------------------------------------------------------ tab completion

    private static CompletableFuture<Suggestions> suggest(String prefix, CommandContext<CommandSourceStack> c,
                                                          SuggestionsBuilder b) {
        String text = b.getRemaining();
        int cut = text.lastIndexOf(' ');
        String before = cut < 0 ? "" : text.substring(0, cut).trim();
        String[] done = before.isEmpty() ? new String[0] : before.split(" +");
        String partial = text.substring(cut + 1).toLowerCase(Locale.ROOT);
        SuggestionsBuilder here = b.createOffset(b.getStart() + cut + 1);
        Collection<String> options = switch (prefix) {
            case "!!stats" -> stats(done, c.getSource());
            case "!!w4ve" -> w4ve(done, c.getSource());
            default -> List.of();
        };
        for (String o : options) {
            if (o.toLowerCase(Locale.ROOT).startsWith(partial)) here.suggest(o);
        }
        return here.buildFuture();
    }

    private static Collection<String> w4ve(String[] done, CommandSourceStack src) {
        int n = done.length;
        if (n == 0) return W4VE_FIRST;
        String first = done[0].toLowerCase(Locale.ROOT);
        if (n == 1 && first.equals("plugin")) return W4VE_PLUGIN;
        if (n == 1 && first.equals("reload")) return List.of("all");
        if (n == 1 && first.equals("permission")) return W4VE_PERMISSION;
        if (n == 2 && first.equals("permission") && (done[1].equals("set") || done[1].equals("remove")))
            return src.getOnlinePlayerNames();
        if (n == 3 && first.equals("permission") && done[1].equals("set")) return LEVELS;
        return List.of();
    }

    /** StatsHelper: query, rank, scoreboard, list, save, del, add_player (its own help). */
    private static Collection<String> stats(String[] done, CommandSourceStack src) {
        int n = done.length;
        if (n == 0) return STATS_FIRST;
        String first = done[0].toLowerCase(Locale.ROOT);
        switch (first) {
            case "query":
                if (n == 1) return src.getOnlinePlayerNames();
                if (n == 2) return STAT_CLASSES;
                if (n == 3) return targets(done[2]);
                return List.of("-uuid", "-tell");
            case "rank":
                if (n == 1) return STAT_CLASSES;
                if (n == 2) return targets(done[1]);
                return List.of("-bot", "-tell");
            case "scoreboard":
                if (n == 1) {
                    List<String> l = new ArrayList<>(STAT_CLASSES);
                    l.add("show");
                    l.add("hide");
                    return l;
                }
                if (done[1].equals("show") || done[1].equals("hide")) return List.of();
                if (n == 2) return targets(done[1]);
                return List.of("-bot");
            case "save":
                if (n == 2) return STAT_CLASSES;
                if (n == 3) return targets(done[2]);
                return List.of();
            case "list":
                return n == 1 ? List.of("-tell") : List.of();
            case "add_player":
                return n == 1 ? src.getOnlinePlayerNames() : List.of();
            default:
                return List.of();
        }
    }

    private static Collection<String> targets(String statClass) {
        Registry<?> registry = switch (statClass.toLowerCase(Locale.ROOT)) {
            case "mined" -> BuiltInRegistries.BLOCK;
            case "used", "broken", "crafted", "picked_up", "dropped" -> BuiltInRegistries.ITEM;
            case "killed", "killed_by" -> BuiltInRegistries.ENTITY_TYPE;
            case "custom" -> BuiltInRegistries.CUSTOM_STAT;
            default -> null;
        };
        if (registry == null) return List.of();
        List<String> out = new ArrayList<>();
        out.add("#all");
        for (ResourceLocation id : registry.keySet()) {
            // StatsHelper does not need the "minecraft:" in front.
            out.add(id.getNamespace().equals("minecraft") ? id.getPath() : id.toString());
        }
        out.sort(null);
        return out;
    }
}
