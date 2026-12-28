# Read after the configured FFmpeg Makefile. Borrowed workers may only
# build static archives and the enabled tools' objects, never executables.
# Unknown upstream lists leave the original default make in charge.
.PHONY: ci-terminal-objects
ci-terminal-objects: $(filter %.a,$(FF_STATIC_DEP_LIBS)) \
                     $(filter %.o,$(foreach p,$(AVPROGS-yes),$(OBJS-$(p))))
