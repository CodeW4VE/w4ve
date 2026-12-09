package xyz.w4ve.companion.mixin;

import net.minecraft.commands.CommandSource;
import net.minecraft.commands.CommandSourceStack;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

/**
 * Who typed the command, as opposed to who it runs as.
 *
 * <p>{@code /execute as Hugo run stats} changes the entity to Hugo but keeps the original
 * {@code source} (the op who typed it). Comparing the two is how the companion tells a player
 * typing {@code /stats} apart from someone running it in their name.
 */
@Mixin(CommandSourceStack.class)
public interface CommandSourceStackAccessor {
    @Accessor("source")
    CommandSource w4ve$source();
}
